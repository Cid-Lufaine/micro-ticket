"""Live demo of the queue at human speed: a friend at the front buys for two friends who are still waiting.

Run by scripts/demo.sh, in two steps because the number of people choosing at once is set in between:
  demo_queue.py create --opens-in 180     publishes "Evento Demo" in the largest venue, queue open now
  demo_queue.py play --event <id>         fills the queue and keeps it moving, one person every few seconds

Ana joins first, Bruno in the middle and Carla near the end. They are real accounts, friends for 30 days; the script
only keeps their place: a person uses them in the browser. Everybody else is a demo account that joins, holds and pays
through the public API. Nobody is let in by the script: queue-service admits the next person when somebody ends.

Ana and Bruno are created with the simulated email and ID check done; Carla does it during the demo, in her profile, before
her page shows the queue (IMP-59). Her place is kept meanwhile.

Whoever already has a ticket can stay in the queue and buy for somebody else: Carla for Diego, a fourth friend.

If Ana has not paid when Bruno is about to enter, the others stop paying, so the queue waits for her.
"""
import argparse
import json
import random
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx

import seeder
from token_stub import make_token

EDGE = "https://traefik"
TITLE = "Evento Demo"
CAST = ("Ana", "Bruno", "Carla")
WAIT_FOR_ANA = 6  # position of Bruno from which the queue waits for her
BEHIND_CARLA = 4
CHOOSING_SEC = (3, 8)
LAST_SEC = 120  # for Bruno and Carla, once the others have finished


def create(opens_in: int) -> None:
    now = datetime.now(UTC)
    with (httpx.Client(base_url=seeder.AUTH, timeout=10) as auth,
          httpx.Client(base_url=seeder.CATALOG, timeout=20) as catalog):
        token = seeder.check(seeder.login(auth, seeder.MANAGER["email"]), 200).json()["access_token"]
        event = seeder.catalog_event(catalog, token, TITLE, "CDMX", "grand_stadium",
                                     now + timedelta(seconds=opens_in), "pop", queue_opens=now)
        # Carla's simulated check is undone, so that every demo starts with it pending (IMP-59).
        carla = seeder.check(seeder.login(auth, seeder.email("Carla")), 200).json()["access_token"]
        seeder.check(auth.delete("/v1/auth/identity-verification", headers=seeder.bearer(carla)), 200)
    print(event["event_id"])


class Person:
    def __init__(self, http: httpx.Client, event: str, profile: dict):
        self.http, self.event = http, event
        self.id, self.name, self.friends = profile["user_id"], profile["name"], profile["friends"]
        self.auth = {"Authorization": f"Bearer {make_token(self.id)}", "X-Event-ID": event}
        self.entry: dict = {}
        self.party: list[str] = []
        self.hold: str | None = None
        self.hold_at = 0.0

    def call(self, method: str, path: str, body: dict | None = None, **headers: str) -> tuple[int, dict]:
        """Status 0 if there was no answer: the next turn of the loop tries again."""
        try:
            r = self.http.request(method, path, json=body, headers=self.auth | headers)
            return r.status_code, r.json() if r.content else {}
        except (httpx.HTTPError, ValueError):
            return 0, {}

    @property
    def status(self) -> str:
        return self.entry.get("status", "")

    def join(self) -> None:
        for _ in range(40):  # event.published may still be on its way
            status, data = self.call("POST", f"/v1/queues/{self.event}/entries")
            if status in (200, 202):
                self.entry = data
                return
            time.sleep(0.5)
        sys.exit(f"{self.name} could not join the queue: {status} {data}")

    def refresh(self) -> None:
        status, data = self.call("GET", f"/v1/queues/{self.event}/entries/{self.entry['entry_id']}")
        if status == 200:
            self.entry = data

    def try_hold(self, showcase: "Showcase") -> None:
        seats = showcase.pick(len(self.party))
        status, data = self.call(
            "POST", "/v1/holds",
            {"event_id": self.event, "seats": [{"seat_id": s, "beneficiary_id": p}
                                               for s, p in zip(seats, self.party, strict=True)]},
            **{"Idempotency-Key": str(uuid.uuid4()), "X-Admission-Pass": self.entry["admission_pass"]})
        if status in (200, 201):
            self.hold = data["id"]
        else:  # the pass has not reached reservation yet, or somebody took one of the seats
            if data.get("code") == "admission_not_ready":
                showcase.give_back(seats)
            self.hold_at = time.monotonic() + 2

    def pay(self) -> bool:
        status, _ = self.call("POST", f"/v1/holds/{self.hold}/checkout",
                              {"payment_method": {"type": "simulated_card", "token": "tok_demo"}},
                              **{"Idempotency-Key": str(uuid.uuid4())})
        self.hold = None
        self.hold_at = time.monotonic() + 3  # only used if it was not paid
        return status in (200, 202)


class Showcase:
    """One section near the stage where everybody buys, so that its map is seen filling up."""

    def __init__(self, http: httpx.Client, event: str):
        plan = seeder.check(http.get(f"/v1/events/{event}/plan"), 200).json()
        off = set(plan["blocked_seats"])

        def free(zone: dict) -> int:
            return sum(s["seat_id"] not in off for r in zone["rows"] for s in r["seats"])

        self.zone = max(plan["zones"], key=free)
        self.name = self.zone["name"]
        self.taken = off

    def pick(self, count: int) -> list[str]:
        rows = self.zone["rows"][:]
        random.shuffle(rows)
        for row in rows:
            run: list[str] = []
            for seat in row["seats"]:
                run = [] if seat["seat_id"] in self.taken else [*run, seat["seat_id"]]
                if len(run) == count:
                    self.taken.update(run)
                    return run
        sys.exit(f"{self.name} has no {count} seats together left: use fewer --people")

    def give_back(self, seats: list[str]) -> None:
        self.taken.difference_update(seats)


def crowd(profiles: list[dict], count: int) -> list[dict]:
    """Demo accounts that are not among the 14 basic ones, which are left free for the presenter."""
    core = len(seeder.GROUPS[0]) + len(seeder.GROUPS[1]) + 2
    people = [p for p in profiles[core:] if p["role"] == "user"]
    if count > len(people):
        sys.exit(f"At most {len(people)} --people with the accounts of this installation")
    return random.sample(people, count)


def where(person: Person) -> str:
    if person.status == "WAITING":
        return f"#{person.entry.get('position', '?')}"
    return {"ADMITTED": "choosing", "DONE": "done", "LEFT": "left"}.get(person.status, person.status.lower())


def play(event: str, people: int, pace: float) -> None:
    profiles = json.loads(seeder.DEMO.read_text(encoding="utf-8"))["profiles"]
    by_name = {p["name"]: p for p in profiles}
    with httpx.Client(base_url=EDGE, verify=False, timeout=8) as http:  # the local certificate is self-signed
        info = seeder.check(http.get(f"/v1/events/{event}"), 200).json()
        opens = datetime.fromisoformat(info["sale_opens_at"]).timestamp()
        showcase = Showcase(http, event)
        ana, bruno, carla = cast = [Person(http, event, by_name[n]) for n in CAST]
        bots = [Person(http, event, p) for p in crowd(profiles, people - len(CAST))]
        order: list[Person] = bots[:]
        order.insert(0, ana)
        order.insert(people // 2 - 1, bruno)
        order.insert(people - 1 - BEHIND_CARLA, carla)
        busy = {p.id for p in order}
        for bot in bots:  # some buy for friends who are not in the queue
            guests = [f for f in bot.friends if f not in busy][:random.randint(0, 2)]
            busy.update(guests)
            bot.party = [bot.id, *guests]
        for person in order:
            person.join()
        for person in cast:
            person.refresh()
        print(f"\n  {TITLE} · {info['venue']['name']}, {info['venue']['city']}\n"
              f"  https://localhost/#/event/{event}\n\n"
              + "".join(f"  {p.name:<6} {seeder.email(p.name):<26} place {p.entry.get('position')} of {people}\n"
                        for p in cast)
              + f"\n  Password of the three: {seeder.PASSWORD}. One browser tab for each; open the link and press"
                f" \"Join the queue\":\n  each one keeps the place above. The others buy in {showcase.name}:"
                " open it to see its seats being taken.\n\n"
                "  Carla has not verified her email and ID: do it first in her Profile. The ID takes 2 minutes, and her place is"
                " kept.\n  Until she finishes, Ana cannot choose her in the list of friends. Ana and Bruno are already verified.\n", flush=True)
        try:
            run(http, event, opens, showcase, cast, bots, pace)
        except KeyboardInterrupt:
            pass
        summary(ana, [bruno, carla], {p["user_id"]: p["name"] for p in profiles})


def run(http, event: str, opens: float, showcase: Showcase, cast: list[Person], bots: list[Person],
        pace: float) -> None:
    ana, bruno, carla = cast
    started, next_pay, sold = time.monotonic(), 0.0, 0
    shown: list = []
    said: set[str] = set()

    def say(text: str) -> None:
        t = int(time.monotonic() - started)
        print(f"  [{t // 60:02}:{t % 60:02}] {text}", flush=True)

    def once(key: str, text: str) -> None:
        if key not in said:
            said.add(key)
            say(text)

    waiting, inside = bots[:], []
    alone_since = 0.0  # when only the three were left
    while waiting or inside or any(p.status in ("WAITING", "ADMITTED") for p in (bruno, carla)):
        if not waiting and not inside:
            alone_since = alone_since or time.monotonic()
            once("last", f"Everybody else has finished. Bruno and Carla have {LAST_SEC // 60} minutes to hold seats (Ctrl+C to end now).")
            # Without this field they have already held seats: they are paying.
            paying = any(p.status == "ADMITTED" and "inactive_expires_at" not in p.entry for p in (bruno, carla))
            if time.monotonic() - alone_since > LAST_SEC and not paying:
                break
        left = opens - time.time()
        if left > 0:
            say(f"The sale opens in {left:.0f} s. Time to log in and join with the three accounts.")
            time.sleep(min(left, 20))
            continue
        once("open", "THE SALE IS OPEN: the first ones go in.")
        for person in cast:
            before = person.status
            if before in ("WAITING", "ADMITTED"):
                person.refresh()
            if person is ana and before == "WAITING" and person.status == "ADMITTED":
                say(">>> Ana goes in. Buy 3 seats together: Ana, Bruno and Carla.")
            if person is not ana and before == "WAITING" and person.status == "ADMITTED":
                say(f">>> {person.name} goes in. With their ticket from Ana, they can still buy for another friend, such as Diego.")
            gift = person.entry.get("holder_ticket")
            if person is not ana and person.status == "WAITING":
                if ana.id in person.entry.get("friends_admitted", ()):
                    once(f"sees-{person.name}", f"    {person.name} ({where(person)}) is told that Ana is already choosing seats.")
                if gift and gift["payer_id"] == ana.id:
                    once(f"gift-{person.name}", f">>> {person.name} ({where(person)}) is told, still in the queue: "
                                                f"Ana bought you a ticket ({gift['seat_id']}).")
        for bot in waiting[:6]:
            bot.refresh()
        now = time.monotonic()
        for bot in [b for b in waiting if b.status != "WAITING"]:
            waiting.remove(bot)
            if bot.status == "ADMITTED":
                inside.append(bot)
                bot.hold_at = now + random.uniform(*CHOOSING_SEC)
        for bot in inside[:]:
            if bot.hold is None and now >= bot.hold_at:
                bot.refresh()
                if bot.status != "ADMITTED":
                    inside.remove(bot)
                else:
                    bot.try_hold(showcase)
        ana_busy = ana.status in ("WAITING", "ADMITTED")
        bruno_next = bruno.status == "WAITING" and bruno.entry.get("position", 99) <= WAIT_FOR_ANA
        if ana_busy and bruno_next:
            once("hold-on", "The queue waits for Ana: Bruno is about to go in and she has not paid yet.")
        else:
            ready = [b for b in inside if b.hold]
            if ready and now >= next_pay:
                next_pay = now + pace * random.uniform(0.7, 1.3)
                if ready[0].pay():
                    inside.remove(ready[0])
                    sold += len(ready[0].party)
        line = (f"waiting {sum(p.status == 'WAITING' for p in cast) + len(waiting):>3} | buying {len(inside)} | tickets {sold:>3} | "
                + " | ".join(f"{p.name} {where(p)}" for p in cast))
        places = [(where(p), len(waiting)) for p in cast]  # one line each time the queue moves
        if places != shown:
            say(line)
            shown = places
        time.sleep(1)
    say("End of the demo.")


def summary(ana: Person, friends: list[Person], names: dict[str, str]) -> None:
    def tickets(person: Person, role: str) -> list[dict]:
        _, data = person.call("GET", f"/v1/tickets?role={role}&limit=100")
        return [t for t in data.get("items", []) if t["event_id"] == person.event and t["status"] == "ISSUED"]

    print("\n  Result")
    paid = tickets(ana, "buyer")
    print(f"  {'OK ' if paid else '-- '} Ana paid {len(paid)} ticket(s)")
    for friend in friends:
        got = [t for t in tickets(friend, "holder") if t["payer_id"] == ana.id]
        print(f"  {'OK ' if got else '-- '} {friend.name} {'has the ticket ' + got[0]['seat_id'] + ', paid by Ana' if got else 'has no ticket from Ana'}")

    for friend in friends:
        for t in tickets(friend, "buyer"):
            print(f"  OK  {friend.name} bought the ticket {t['seat_id']} for {names.get(t['holder_id'], t['holder_id'])}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="demo")
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--opens-in", type=int, required=True)
    p = sub.add_parser("play")
    p.add_argument("--event", required=True)
    p.add_argument("--people", type=int, required=True)
    p.add_argument("--pace", type=float, required=True)
    args = parser.parse_args()
    if args.cmd == "create":
        create(args.opens_in)
    else:
        play(args.event, args.people, args.pace)


if __name__ == "__main__":
    main()
