"""Seeds 12 diverse upcoming concerts (owned by famous artist managers across all 9 genres)
and issues real paid upcoming tickets for showcase famous users and their >=24h friends.

Everything runs strictly through the live HTTP APIs (catalog -> RabbitMQ -> queue -> reservation -> payment):
  - Events are created & published by real band/artist manager accounts (queen@, daft.punk@, cafe.tacvba@, etc.).
  - Tickets are purchased through real holds + checkout so seats are SOLD, payments are SUCCEEDED,
    manager sales totals show real revenue, and users immediately see tickets in /tickets.html
    (both "In my name" and "Paid by me", ready for R12 cancellation + refund testing).

Usage:
  python3 scripts/seed_events_tickets.py   (Windows, from Git Bash: py scripts/seed_events_tickets.py)

The start of the platform already created the artists, the buyers and these concerts (seeder.py uses the same list);
here they are found by title, or created if they are missing. Part of each venue starts taken, by demand
(occupancy.py), as in the events of the seeder.
"""
from __future__ import annotations

import json
import shutil
import ssl
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from occupancy import occupied

BASE = "https://localhost"
RUN = Path(__file__).resolve().parent / "run.sh"
PASSWORD = "TicketGuard2026"
SSL_CTX = ssl._create_unverified_context()

# 12 diverse concerts across all 9 TicketGuard genres, 3 cities, and 3 venue sizes
CONCERTS: list[dict[str, Any]] = [
    {
        "manager_email": "queen@ticketguard.test",
        "title": "Queen — Rhapsody Stadium Night",
        "genre": "rock",
        "city": "CDMX",
        "shape": "stadium",
        "days_ahead": 45,
        "price_mult": 1.2,
    },
    {
        "manager_email": "daft.punk@ticketguard.test",
        "title": "Daft Punk — Alive Encore 2027",
        "genre": "electronic",
        "city": "MTY",
        "shape": "auditorium",
        "days_ahead": 52,
        "price_mult": 1.3,
    },
    {
        "manager_email": "cafe.tacvba@ticketguard.test",
        "title": "Café Tacvba — Un Viaje Sinfónico",
        "genre": "latin",
        "city": "CDMX",
        "shape": "auditorium",
        "days_ahead": 58,
        "price_mult": 1.0,
    },
    {
        "manager_email": "arctic.monkeys@ticketguard.test",
        "title": "Arctic Monkeys — AM Midnight Tour",
        "genre": "indie",
        "city": "GDL",
        "shape": "auditorium",
        "days_ahead": 64,
        "price_mult": 1.1,
    },
    {
        "manager_email": "taylor.swift@ticketguard.test",
        "title": "Taylor Swift — Eras Special Night",
        "genre": "pop",
        "city": "CDMX",
        "shape": "stadium",
        "days_ahead": 70,
        "price_mult": 1.5,
    },
    {
        "manager_email": "coldplay@ticketguard.test",
        "title": "Coldplay — Spheres Under the Stars",
        "genre": "pop",
        "city": "MTY",
        "shape": "stadium",
        "days_ahead": 76,
        "price_mult": 1.4,
    },
    {
        "manager_email": "miles.davis@ticketguard.test",
        "title": "Miles Davis — Kind of Blue Tribute",
        "genre": "jazz",
        "city": "GDL",
        "shape": "theater",
        "days_ahead": 82,
        "price_mult": 0.9,
    },
    {
        "manager_email": "hans.zimmer@ticketguard.test",
        "title": "Hans Zimmer — Film Scores Live",
        "genre": "classical",
        "city": "CDMX",
        "shape": "theater",
        "days_ahead": 88,
        "price_mult": 1.25,
    },
    {
        "manager_email": "john.mayer@ticketguard.test",
        "title": "John Mayer — Solo Acoustic Session",
        "genre": "acoustic",
        "city": "GDL",
        "shape": "theater",
        "days_ahead": 94,
        "price_mult": 1.0,
    },
    {
        "manager_email": "kendrick.lamar@ticketguard.test",
        "title": "Kendrick Lamar — Grand National Live",
        "genre": "other",
        "city": "MTY",
        "shape": "stadium",
        "days_ahead": 100,
        "price_mult": 1.3,
    },
    {
        "manager_email": "bad.bunny@ticketguard.test",
        "title": "Bad Bunny — Noche de Verano",
        "genre": "latin",
        "city": "GDL",
        "shape": "stadium",
        "days_ahead": 106,
        "price_mult": 1.4,
    },
    {
        "manager_email": "metallica@ticketguard.test",
        "title": "Metallica — M72 Thunder Night",
        "genre": "rock",
        "city": "MTY",
        "shape": "auditorium",
        "days_ahead": 112,
        "price_mult": 1.25,
    },
]

# Pre-issued ticket purchases: (concert_index, buyer_email, [beneficiary_emails_excluding_buyer_optional])
# Every beneficiary is verified to be a >= 24 h eligible friend of the buyer!
PURCHASE_PLANS: list[tuple[int, str, list[str]]] = [
    # Checo Pérez buys 4 upcoming concerts (some with his >=24h eligible friends)
    (0, "checo.perez@ticketguard.test", ["max.verstappen@ticketguard.test", "fernando.alonso@ticketguard.test"]),
    (1, "checo.perez@ticketguard.test", ["carlos.sainz@ticketguard.test"]),
    (2, "checo.perez@ticketguard.test", ["canelo.alvarez@ticketguard.test", "hugo.sanchez@ticketguard.test"]),
    (5, "checo.perez@ticketguard.test", []),
    # Lionel Messi buys 3 upcoming concerts (including one where he pays for Checo!)
    (5, "lionel.messi@ticketguard.test", ["diego.maradona@ticketguard.test", "ronaldinho.gaucho@ticketguard.test"]),
    (10, "lionel.messi@ticketguard.test", ["andres.iniesta@ticketguard.test", "xavi.hernandez@ticketguard.test"]),
    (3, "lionel.messi@ticketguard.test", ["checo.perez@ticketguard.test"]),
    # Albert Einstein buys 3 upcoming concerts
    (7, "albert.einstein@ticketguard.test", ["marie.curie@ticketguard.test", "isaac.newton@ticketguard.test"]),
    (6, "albert.einstein@ticketguard.test", ["alan.turing@ticketguard.test", "ada.lovelace@ticketguard.test"]),
    (0, "albert.einstein@ticketguard.test", ["carl.sagan@ticketguard.test"]),
    # Peter Parker buys 3 upcoming concerts
    (3, "peter.parker@ticketguard.test", ["miles.morales@ticketguard.test", "gwen.stacy@ticketguard.test"]),
    (9, "peter.parker@ticketguard.test", ["tony.stark@ticketguard.test", "steve.rogers@ticketguard.test"]),
    (4, "peter.parker@ticketguard.test", ["natasha.romanoff@ticketguard.test"]),
    # Additional famous buyers so EVERY single one of the 12 artist managers has live sales!
    (4, "checo.perez@ticketguard.test", ["lewis.hamilton@ticketguard.test"]),
    (8, "albert.einstein@ticketguard.test", ["richard.feynman@ticketguard.test"]),
    (11, "peter.parker@ticketguard.test", ["bruce.wayne@ticketguard.test", "clark.kent@ticketguard.test"]),
    (1, "lionel.messi@ticketguard.test", ["luis.suarez@ticketguard.test"]),
    (2, "peter.parker@ticketguard.test", ["matt.murdock@ticketguard.test"]),
    (6, "lionel.messi@ticketguard.test", ["rafael.nadal@ticketguard.test"]),
    (7, "checo.perez@ticketguard.test", ["patricio.oward@ticketguard.test"]),
    (8, "lionel.messi@ticketguard.test", ["angel.di.maria@ticketguard.test"]),
    (9, "albert.einstein@ticketguard.test", ["mario.molina@ticketguard.test"]),
    (10, "checo.perez@ticketguard.test", ["rafael.marquez@ticketguard.test"]),
    (11, "lionel.messi@ticketguard.test", ["marie.curie@ticketguard.test"]),
]


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def api(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    token: str | None = None,
    event_id: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    headers = {"X-Request-ID": str(uuid.uuid4())}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if event_id:
        headers["X-Event-ID"] = event_id
    if body is not None:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, context=SSL_CTX, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = raw
        return exc.code, payload


def set_psp(approval_rate: float | None = None, reset: bool = False) -> None:
    # which(): Windows would look for its own bash (WSL) before the one of the PATH.
    cmd = [shutil.which("bash") or "bash", RUN.as_posix(), "psp"]
    if reset:
        cmd.append("--reset")
    else:
        cmd.extend(["--approval-rate", str(approval_rate), "--delay-ms", "80"])
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def login_cached(cache: dict[str, dict[str, Any]], email: str) -> dict[str, Any]:
    if email in cache:
        return cache[email]
    st, data = api("POST", "/v1/auth/login", {"email": email, "password": PASSWORD})
    if st != 200:
        raise RuntimeError(f"Login failed for {email}: {st} {data}")
    entry = {
        "token": data["access_token"],
        "user_id": data["user"].get("user_id") or data["user"].get("id"),
        "email": email,
    }
    cache[email] = entry
    return entry


def ensure_concert(auth_cache: dict[str, dict[str, Any]], spec: dict[str, Any], now: datetime) -> dict[str, Any]:
    mgr = login_cached(auth_cache, spec["manager_email"])
    # Check if manager already created this concert title
    st, existing = api("GET", "/v1/manager/events?limit=50", token=mgr["token"])
    if st == 200:
        for ev in existing.get("items", []):
            if ev["title"] == spec["title"] and ev["status"] == "ON_SALE":
                st_p, plan = api("GET", f"/v1/events/{ev['id']}/plan")
                if st_p == 200:
                    return {"id": ev["id"], "title": ev["title"], "zones": plan["zones"],
                            "taken": set(plan["blocked_seats"]), "created": False}

    st, venues = api("GET", f"/v1/venues?city={spec['city']}")
    if st != 200:
        raise RuntimeError(f"Failed to list venues for {spec['city']}: {st} {venues}")
    venue = next(v for v in venues["items"] if v["shape"] == spec["shape"])
    st, layout = api("GET", f"/v1/venues/{venue['id']}/plan")
    if st != 200:
        raise RuntimeError(f"Failed to get venue plan {venue['id']}: {st} {layout}")

    prices = [
        {"zone_id": z["zone_id"], "amount_minor": int(round(z["default_price_minor"] * spec["price_mult"] / 5000)) * 5000}
        for z in layout["zones"]
    ]
    blocked = occupied(layout["zones"], layout["plan"]["stage"], spec["title"])
    opens = now - timedelta(minutes=2)
    queue_opens = now - timedelta(minutes=17)

    created_ev = None
    for offset in range(180):
        starts = (now + timedelta(days=spec["days_ahead"] + offset)).replace(hour=20, minute=0, second=0, microsecond=0)
        event_date = (starts - timedelta(hours=6)).date().isoformat()
        body = {
            "venue_id": venue["id"],
            "title": spec["title"],
            "genre": spec["genre"],
            "event_date": event_date,
            "starts_at": _iso_z(starts),
            "sale_opens_at": _iso_z(opens),
            "queue_opens_at": _iso_z(queue_opens),
            "prices": prices,
            "cancellation_window_hours": 48,
            "blocked_seats": sorted(blocked),
        }
        st, resp = api("POST", "/v1/manager/events", body, token=mgr["token"])
        if st == 201:
            created_ev = resp
            break
        if st == 409 and isinstance(resp, dict) and resp.get("code") == "venue_date_taken":
            continue
        raise RuntimeError(f"Failed to create event {spec['title']}: {st} {resp}")

    assert created_ev is not None
    st, pub = api("POST", f"/v1/manager/events/{created_ev['id']}/publish", token=mgr["token"])
    if st != 200:
        raise RuntimeError(f"Failed to publish {spec['title']}: {st} {pub}")

    st_p, plan = api("GET", f"/v1/events/{created_ev['id']}/plan")
    if st_p != 200:
        raise RuntimeError(f"Failed to read plan for {created_ev['id']}: {st_p} {plan}")
    return {"id": created_ev["id"], "title": spec["title"], "zones": plan["zones"], "taken": blocked, "created": True}


def adjacent_seats(event: dict[str, Any], count: int) -> list[str]:
    """The first free seats next to each other, from the first zone on. They are noted as taken."""
    for zone in event["zones"]:
        for row in zone["rows"]:
            run: list[str] = []
            for seat in row["seats"]:
                run = [] if seat["seat_id"] in event["taken"] else [*run, seat["seat_id"]]
                if len(run) == count:
                    event["taken"].update(run)
                    return run
    raise RuntimeError(f"No {count} adjacent seats left in {event['title']}")


def buy_tickets(
    auth_cache: dict[str, dict[str, Any]],
    event: dict[str, Any],
    buyer_email: str,
    friend_emails: list[str],
) -> tuple[bool, str]:
    buyer = login_cached(auth_cache, buyer_email)
    beneficiaries = [buyer["user_id"]]
    for f_email in friend_emails:
        beneficiaries.append(login_cached(auth_cache, f_email)["user_id"])

    # Wait for queue to accept entry (event.published might take 1-2 s)
    entry = None
    for _ in range(20):
        st, data = api("POST", f"/v1/queues/{event['id']}/entries", token=buyer["token"])
        if st in (200, 201):
            entry = data
            break
        if st == 409 and isinstance(data, dict) and data.get("code") == "already_has_ticket":
            return False, "already has ticket"
        time.sleep(0.5)
    if not entry:
        return False, f"queue join failed ({st} {data})"

    entry_id = entry.get("id") or entry.get("entry_id")
    admission_pass = entry.get("admission_pass")
    for _ in range(30):
        if admission_pass:
            break
        st, status_data = api("GET", f"/v1/queues/{event['id']}/entries/{entry_id}", token=buyer["token"])
        if st == 200 and status_data.get("admission_pass"):
            admission_pass = status_data["admission_pass"]
            break
        time.sleep(0.4)
    if not admission_pass:
        return False, "no admission pass received"

    chosen_seats = adjacent_seats(event, len(beneficiaries))
    hold_body = {
        "event_id": event["id"],
        "seats": [{"seat_id": sid, "beneficiary_id": bid} for sid, bid in zip(chosen_seats, beneficiaries)],
    }
    hold_data = None
    for _ in range(20):
        st, resp = api(
            "POST",
            "/v1/holds",
            hold_body,
            token=buyer["token"],
            event_id=event["id"],
            extra_headers={
                "Idempotency-Key": str(uuid.uuid4()),
                "X-Admission-Pass": admission_pass,
            },
        )
        if st in (200, 201):
            hold_data = resp
            break
        if isinstance(resp, dict) and resp.get("code") in ("admission_not_ready", "sale_not_open", "event_not_found"):
            time.sleep(0.5)
            continue
        if isinstance(resp, dict) and resp.get("code") == "seats_unavailable":  # sold in an earlier run
            chosen_seats = adjacent_seats(event, len(beneficiaries))
            hold_body["seats"] = [{"seat_id": s, "beneficiary_id": b} for s, b in zip(chosen_seats, beneficiaries)]
            continue
        if isinstance(resp, dict) and resp.get("code") in ("already_has_ticket", "beneficiary_already_has_ticket"):
            return False, resp["code"]
        return False, f"hold failed: {st} {resp}"
    if not hold_data:
        return False, "hold timed out waiting for admission"

    st, checkout = api(
        "POST",
        f"/v1/holds/{hold_data['id']}/checkout",
        {"payment_method": {"type": "simulated_card", "token": "tok_seed_ok"}},
        token=buyer["token"],
        event_id=event["id"],
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    if st != 200:
        return False, f"checkout failed: {st} {checkout}"
    return True, f"order={checkout.get('order_id', '')[:8]} seats={len(chosen_seats)}"


def main() -> None:
    now = datetime.now(timezone.utc)
    auth_cache: dict[str, dict[str, Any]] = {}

    print("1) Creating & publishing 12 varied upcoming artist concerts...")
    events: list[dict[str, Any]] = []
    created_cnt = 0
    for spec in CONCERTS:
        ev = ensure_concert(auth_cache, spec, now)
        events.append(ev)
        if ev["created"]:
            created_cnt += 1
        print(f"   [{'NEW' if ev['created'] else 'OK '}] {ev['title']} ({spec['genre']}, {spec['city']}) -> {ev['id']}")

    print("   Waiting 3s for RabbitMQ event.published propagation...")
    time.sleep(3)

    print("2) Issuing real paid upcoming tickets via queue -> hold -> checkout -> payment...")
    set_psp(approval_rate=1.0)
    ok_orders = 0
    total_tickets = 0
    try:
        for ev_idx, buyer_email, friends in PURCHASE_PLANS:
            ev = events[ev_idx]
            ok, msg = buy_tickets(auth_cache, ev, buyer_email, friends)
            if ok:
                ok_orders += 1
                total_tickets += 1 + len(friends)
            print(f"   [{'OK  ' if ok else 'SKIP'}] {buyer_email:34s} -> {ev['title']:36s} ({msg})")
    finally:
        set_psp(reset=True)

    print(f"Done: {created_cnt} new concerts ({len(events)} total), {ok_orders} paid orders ({total_tickets} tickets issued).")


if __name__ == "__main__":
    main()
