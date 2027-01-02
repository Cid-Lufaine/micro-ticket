"""Demo test data: accounts in auth-service, profiles and friendships in profile-service, events in catalog-service.

  python seeder.py auto                       on stack start-up (`seeder` service): only if there is no data
  bash scripts/run.sh seeder event --opens-in 40 [--queue-in 0] [--city GDL]   a quick test event
  bash scripts/new-event.sh <queue_sec> <sale_sec> [city]                  the same, with the queue set

Everything goes through the real services: accounts in auth, names and friendships in profile (which publishes
friendship.created), events created and published by the manager in catalog (which publishes event.published).
A test event takes the city's theater on the first free day from 30 days ahead (R13: one show per venue and day).

Writes scripts/out/demo/demo.json (mounted at /demo; not served by the web client, which reads catalog and
profile): the events with their plan and each account's name, email and friends, for the verifiers and the e2e
tests. It stores no tokens or passwords.
"""
import argparse
import json
import os
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import combinations
from pathlib import Path

import httpx

import catalog as stub_catalog
import occupancy
import seed_users
from seed_events_tickets import CONCERTS
from stubkit import iso
from ticketguard_common.auth import issue_service_token

AUTH = os.environ.get("AUTH_URL", "http://auth-service:8000")
DEMO = Path("/demo/demo.json")
PASSWORD = "TicketGuard2026"
QUEUE_DEFAULT_MIN = 15  # QUEUE_OPENS_BEFORE_SALE_MIN of queue-service
DOMAIN = "ticketguard.test"
GROUPS = [["Ana", "Bruno", "Carla", "Diego", "Elena", "Fabián"],
          ["Gabriela", "Hugo", "Irene", "Javier", "Karla", "Luis"]]
MANAGER = {"name": "Marta (manager)", "email": f"manager@{DOMAIN}", "role": "manager", "verified": True}
UNVERIFIED = {"name": "Samuel (unverified)", "email": f"unverified@{DOMAIN}", "role": "user",
              "verified": False}
# Created without the simulated email and ID check of the profile: doing it is part of the queue demo (IMP-59).
NOT_CHECKED = "Carla"
# Part of each demo venue already taken at the start (IMP-47): it does not go on sale and the map draws it taken.
# The test events (seeder event, new-event.sh) are complete: the e2e tests choose fixed seats.
# How many in each zone: occupancy.demand.


def email(name: str) -> str:
    plain = name.lower().translate(str.maketrans("áéíóúñ", "aeioun"))
    return f"{plain}@{DOMAIN}"


def wait_for_auth(http: httpx.Client) -> None:
    deadline = time.monotonic() + 120
    while True:
        try:
            if http.get("/health/ready").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            sys.exit("auth-service did not answer in 2 min")
        time.sleep(2)


def login(http: httpx.Client, address: str) -> httpx.Response:
    return http.post("/v1/auth/login", json={"email": address, "password": PASSWORD})


def create(http: httpx.Client, person: dict) -> str:
    """Creates the account (or reuses it if an earlier try left it) and returns its user_id."""
    body = {"email": person["email"], "password": PASSWORD}
    # Not the public registration: the demo password does not meet its rules (IMP-56).
    token = issue_service_token(os.environ["SERVICE_TOKEN_SECRET"], issuer="seeder",
                                audience="auth-service", scope="accounts:seed")
    r = http.post("/internal/v1/accounts", headers={"Authorization": f"Bearer {token}"},
                  json=body | {"role": person["role"], "verified": person["verified"],
                               "identity_verified": person["verified"] and person["name"] != NOT_CHECKED})
    if r.status_code == 201:
        return r.json()["user_id"]
    if r.status_code == 409:
        r = login(http, person["email"])
        if r.status_code == 200:
            return r.json()["user"]["user_id"]
    sys.exit(f"{person['email']} could not be created: {r.status_code} {r.text}")


def write(demo: dict) -> None:
    DEMO.parent.mkdir(parents=True, exist_ok=True)
    tmp = DEMO.with_suffix(".tmp")
    tmp.write_text(json.dumps(demo, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(DEMO)


# --- Real services (auto): accounts in auth, profiles and friendships in profile, events in catalog ---

CATALOG = os.environ.get("CATALOG_URL", "http://catalog-service:8000")
PROFILE = os.environ.get("PROFILE_URL", "http://profile-service:8000")
# (name, genre, catalog city id, venue shape, seconds from start-up until the sale opens)
# theater: square, 900 seats · auditorium: fan, about 2,000 · stadium: ellipse, about 5,000 ·
# grand stadium: ellipse with three tiers, 20,000
CATALOG_EVENTS = [("Rock Night", "rock", "MTY", "auditorium", -60),
                  ("Indie Festival", "indie", "CDMX", "stadium", 180),
                  ("Symphony Orchestra", "classical", "GDL", "theater", 7200),
                  ("World Tour", "pop", "CDMX", "grand_stadium", -60),
                  ("Northern Rock Fest", "rock", "MTY", "grand_stadium", 3600),
                  ("Latin Legends", "latin", "GDL", "grand_stadium", 86400)]
TEST_SHAPE = "theater"  # the e2e tests pick fixed seats of the theater (Z1-R03-S10...)


def wait_ready(http: httpx.Client, name: str) -> None:
    deadline = time.monotonic() + 120
    while True:
        try:
            if http.get("/health/ready").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            sys.exit(f"{name} did not become ready within 2 min")
        time.sleep(2)


def check(r: httpx.Response, *expected: int) -> httpx.Response:
    if r.status_code not in expected:
        sys.exit(f"{r.request.method} {r.request.url.path}: {r.status_code} {r.text}")
    return r


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def wait_profile(profile: httpx.Client, token: str) -> None:
    """The profile appears when profile-service consumes user.registered."""
    deadline = time.monotonic() + 60
    while profile.get("/v1/profile/me", headers=bearer(token)).status_code == 404:
        if time.monotonic() > deadline:
            sys.exit("profile-service did not create the profiles (is user.registered flowing?)")
        time.sleep(0.5)


def catalog_event(catalog: httpx.Client, token: str, name: str, city: str, shape: str, opens: datetime,
                  genre: str = "other", occupied: bool = True,
                  queue_opens: datetime | None = None, starts_at: datetime | None = None,
                  price_mult: float = 1) -> dict:
    """Created and published by the manager through catalog, which sends event.published. Part of each
    venue starts occupied (blocked_seats): it never goes on sale and the map paints it taken. The show is
    30 days after the sale opens (or at starts_at), or the next day free at that venue (R13)."""
    venues = check(catalog.get("/v1/venues", params={"city": city}), 200).json()["items"]
    venue = next(v for v in venues if v["shape"] == shape)
    layout = check(catalog.get(f"/v1/venues/{venue['id']}/plan"), 200).json()
    blocked = occupancy.occupied(layout["zones"], layout["plan"]["stage"], name) if occupied else set()
    prices = [{"zone_id": z["zone_id"], "amount_minor": round(z["default_price_minor"] * price_mult / 5000) * 5000
               if price_mult != 1 else z["default_price_minor"]} for z in layout["zones"]]
    for extra_days in range(366):
        starts = (starts_at or opens + timedelta(days=30)) + timedelta(days=extra_days)
        body = {"venue_id": venue["id"], "title": name, "genre": genre,
                "event_date": (starts - timedelta(hours=6)).date().isoformat(),  # venue time, UTC-6
                "starts_at": iso(starts), "sale_opens_at": iso(opens), "prices": prices,
                "blocked_seats": sorted(blocked)}
        if queue_opens is not None:
            body["queue_opens_at"] = iso(queue_opens)
        r = catalog.post("/v1/manager/events", headers=bearer(token), json=body)
        if r.status_code != 409 or r.json().get("code") != "venue_date_taken":
            break
    created = check(r, 201).json()
    check(catalog.post(f"/v1/manager/events/{created['id']}/publish", headers=bearer(token)), 200)
    return describe(catalog, created["id"])


def describe(catalog: httpx.Client, event_id: str) -> dict:
    """A published event as demo.json keeps it."""
    event = check(catalog.get(f"/v1/events/{event_id}"), 200).json()
    plan = check(catalog.get(f"/v1/events/{event_id}/plan"), 200).json()
    return {"event_id": event["id"], "owner_id": None, "venue_id": event["venue"]["id"], "name": event["title"],
            "genre": event["genre"], "venue_class": event["venue"]["venue_class"], "queue_opens_at": event["queue_opens_at"], "sale_opens_at": event["sale_opens_at"],
            "starts_at": event["starts_at"], "city": event["venue"]["city"],
            "venue_name": event["venue"]["name"], "capacity": event["venue"]["capacity"] - len(plan["blocked_seats"]),
            "zones": plan["zones"], "plan": plan["plan"], "off_sale": plan["blocked_seats"]}


def artist_concerts(http: httpx.Client, catalog: httpx.Client, known: set[str]) -> Iterator[dict]:
    """The concerts that the artists offer themselves, already on sale. One that seed_events_tickets.py created
    before is taken as it is. Their tickets are sold by that script, because it needs the event stack."""
    now = datetime.now(UTC)
    for spec in CONCERTS:
        if spec["title"] in known:
            continue
        r = login(http, spec["manager_email"])
        if r.status_code != 200:  # SEED_USERS is too low for the artists
            print(f"  {spec['title']}: skipped, there is no account {spec['manager_email']}")
            continue
        artist = r.json()
        mine = check(catalog.get("/v1/manager/events", params={"limit": 50},
                                 headers=bearer(artist["access_token"])), 200).json()["items"]
        found = next((e for e in mine if e["title"] == spec["title"] and e["status"] == "ON_SALE"), None)
        starts = (now + timedelta(days=spec["days_ahead"])).replace(hour=20, minute=0, second=0, microsecond=0)
        shown = describe(catalog, found["id"]) if found else catalog_event(
            catalog, artist["access_token"], spec["title"], spec["city"], spec["shape"], now - timedelta(minutes=2),
            spec["genre"], starts_at=starts, price_mult=spec["price_mult"])
        yield shown | {"owner_id": artist["user"]["user_id"]}


def add_missing_events(http: httpx.Client, catalog: httpx.Client) -> None:
    """With data already present, only the demo events that a newer version added. They go last in demo.json."""
    demo = json.loads(DEMO.read_text(encoding="utf-8"))
    known = {e["name"] for e in demo["events"]}
    missing = [e for e in CATALOG_EVENTS if e[0] not in known]
    manager = check(login(http, MANAGER["email"]), 200).json() if missing else None
    for name, genre, city, shape, opens_in in missing:
        shown = catalog_event(catalog, manager["access_token"], name, city, shape,
                              datetime.now(UTC) + timedelta(seconds=opens_in), genre)
        demo["events"].append(shown | {"owner_id": manager["user"]["user_id"]})
        write(demo)  # one by one: a restart does not repeat the ones already published
        print(f"Added {name} ({shown['city']}, {shape}): {shown['capacity']} on sale; opens {shown['sale_opens_at']}")
    added = bool(missing)
    for shown in artist_concerts(http, catalog, known):
        demo["events"].append(shown)
        write(demo)
        added = True
        print(f"Added {shown['name']} ({shown['city']}): {shown['capacity']} on sale")
    if not added:
        print("Data already present: nothing created (deploy/reset-data.sh starts from scratch).")


def auto() -> None:
    with (httpx.Client(base_url=AUTH, timeout=10) as http,
          httpx.Client(base_url=CATALOG, timeout=10) as catalog,
          httpx.Client(base_url=PROFILE, timeout=10) as profile):
        wait_for_auth(http)
        wait_ready(catalog, "catalog-service")
        wait_ready(profile, "profile-service")
        if login(http, MANAGER["email"]).status_code == 200:
            if DEMO.exists():
                add_missing_events(http, catalog)
                return
            sys.exit("Accounts exist but demo.json is missing: reset the data with deploy/reset-data.sh.")
        now = datetime.now(UTC)
        people = [{"name": n, "email": email(n), "role": "user", "verified": True, "group": g}
                  for g, names in enumerate(GROUPS) for n in names] + [MANAGER, UNVERIFIED]
        for person in people:
            person["user_id"] = create(http, person)
            person["token"] = check(login(http, person["email"]), 200).json()["access_token"]
        for person in people:
            wait_profile(profile, person["token"])
            check(profile.patch("/v1/profile/me", json={"name": person["name"]},
                                headers=bearer(person["token"])), 200)
        # Friendships are not made through the API: they would be dated now and R4 (24 h before the sale)
        # would reject them. The profile-demo-seed container creates them from demo.json, dated 30 days ago.
        friendships = 0
        friends = {p["user_id"]: [] for p in people}
        for g in range(len(GROUPS)):
            group = [p for p in people if p.get("group") == g]
            for a, b in combinations([p["user_id"] for p in group], 2):
                friends[a].append(b)
                friends[b].append(a)
                friendships += 1
        manager = next(p for p in people if p["role"] == "manager")
        events = []
        for name, genre, city, shape, opens_in in CATALOG_EVENTS:
            shown = catalog_event(catalog, manager["token"], name, city, shape, now + timedelta(seconds=opens_in),
                                  genre)
            events.append(shown | {"owner_id": manager["user_id"]})
    core_profiles = [{"user_id": p["user_id"], "name": p["name"], "email": p["email"],
                      "role": p["role"], "friends": friends[p["user_id"]]} for p in people]
    extra_profiles = seed_users.seed_extra_users(
        core_profiles,
        auth_url=AUTH,
        profile_url=PROFILE,
        password=PASSWORD,
        service_token_secret=os.environ["SERVICE_TOKEN_SECRET"],
    )
    with httpx.Client(base_url=AUTH, timeout=10) as http, httpx.Client(base_url=CATALOG, timeout=10) as catalog:
        events += artist_concerts(http, catalog, set())
    write({"generated_at": iso(now), "events": events,
           "profiles": [*core_profiles, *extra_profiles]})
    total_profiles = len(core_profiles) + len(extra_profiles)
    total_friendships = friendships + sum(len(p["friends"]) + len(p["recent_friends"]) for p in extra_profiles) // 2
    print(f"Created {total_profiles} accounts (password {PASSWORD}) and {len(events)} events published by "
          f"catalog-service; {total_friendships} friendships follow from profile-demo-seed.")
    for e in events:
        print(f"  {e['name']} ({e['city']}, {e['plan']['shape']}): {e['capacity']} on sale, "
              f"{len(e['off_sale'])} taken; opens {e['sale_opens_at']}")


def new_event(opens_in: int, city: str, queue_in: int | None = None, shape: str = TEST_SHAPE,
              occupied: bool = False) -> None:
    """A test event in catalog (published by the demo manager), added first to demo.json. With occupied it is one
    more demo event, with seats already taken, and goes last: the tests use the first one."""
    if queue_in is not None and not 0 <= queue_in <= opens_in:
        sys.exit("The queue must open between now and the sale (0 <= queue <= sale).")
    demo = json.loads(DEMO.read_text(encoding="utf-8"))
    now = datetime.now(UTC)
    name = f"Concert {now:%H:%M:%S}"
    queue_opens = None if queue_in is None else now + timedelta(seconds=queue_in)
    with (httpx.Client(base_url=AUTH, timeout=10) as http,
          httpx.Client(base_url=CATALOG, timeout=10) as catalog):
        token = check(login(http, MANAGER["email"]), 200).json()["access_token"]
        cities = check(catalog.get("/v1/cities"), 200).json()["items"]
        match = next((c["id"] for c in cities if city.casefold() in (c["id"].casefold(), c["name"].casefold())),
                     None)
        if match is None:
            sys.exit(f"Unknown city {city!r}; catalog has: {', '.join(c['id'] for c in cities)}.")
        manager = next(p["user_id"] for p in demo["profiles"] if p["role"] == "manager")
        shown = catalog_event(catalog, token, name, match, shape, now + timedelta(seconds=opens_in),
                              "pop", occupied=occupied, queue_opens=queue_opens) | {"owner_id": manager}
    demo["events"].insert(len(demo["events"]) if occupied else 0, shown)
    write(demo)
    queue = shown["queue_opens_at"] or f"{QUEUE_DEFAULT_MIN} min before the sale"
    print(f"event_id={shown['event_id']} name={name} city={shown['city']} queue_opens_at={queue} "
          f"sale_opens_at={shown['sale_opens_at']}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="seeder")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auto")
    e = sub.add_parser("event")
    e.add_argument("--opens-in", type=int, default=60, help="seconds until the sale opens")
    e.add_argument("--queue-in", type=int, help="seconds until the queue opens (default: "
                                                    f"{QUEUE_DEFAULT_MIN} min before the sale)")
    e.add_argument("--city", default="GDL", help="catalog city id or name (CDMX, MTY, GDL)")
    e.add_argument("--shape", choices=stub_catalog.VENUES, default=TEST_SHAPE, help="type of venue")
    e.add_argument("--occupied", action="store_true", help="with part of the seats already taken, as the demo events")
    args = parser.parse_args()
    if args.cmd == "auto":
        auto()
    else:
        new_event(args.opens_in, args.city, args.queue_in, args.shape, args.occupied)


if __name__ == "__main__":
    main()
