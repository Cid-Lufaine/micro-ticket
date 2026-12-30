"""E1. Last seats. SCENARIO = a | b | c | e.

a: 200 accounts, the same block of 6.  b: 200 random blocks on 10 seats.
c: 40 accounts, each 5 times at once with the same key.  (d): in a, b and c the winners pay, twice
at once with the same key.  e: 1,500 buyers (BUYERS) for 1,000 seats, until they run out; whoever is
still waiting has to be told (R19): "sold_out_notice" is the time since the last sale.
"""
import os
import random
import time
import uuid

import gevent
from gevent.event import Event
from locust import task
from locust.exception import StopUser

from common import ROWS, Account, Base, record, seed_user

S = os.environ["SCENARIO"]
N = {"a": 200, "b": 200, "c": 40, "e": int(os.environ.get("BUYERS", "1500"))}[S]
GO = Event()
state = {"next": 0, "arrived": 0, "done": 0, "sold": 0, "sold_at": None}
free = [s for r in ROWS for s in r]
CAPACITY = len(free)
random.seed(f"{S}{os.environ.get('REP', '1')}")


class Buyer(Base):
    told_at_the_door = False

    def on_start(self):
        self.i = state["next"]
        state["next"] += 1
        # a-c: the first of each group of 6 friends of the seed, without sharing groups; e: new accounts.
        group = {"a": 0, "b": 200, "c": 400}.get(S, 0) + self.i
        self.people = [seed_user(group * 6 + m) for m in range(6)]
        self.a = Account(self.client, None if S == "e" else self.people[0])

    def admitted(self):
        while True:
            status, data = self.a.join()
            if status in (200, 202):
                break
            if data.get("code") == "sold_out":  # arrives late: told at the door, does not insist
                self.told_at_the_door = True
                return False
            gevent.sleep(1)
        return self.a.wait_admitted()

    @task
    def journey(self):
        try:
            if S == "e":
                self.sellout()
            else:
                self.burst()
        finally:
            state["done"] += 1
            if state["done"] >= N:
                gevent.spawn_later(1, self.environment.runner.quit)
        raise StopUser()

    def burst(self):
        ok = self.admitted() and self.a.ready()
        if not ok:
            record("not_admitted", 0, 0, 0)
        state["arrived"] += 1
        if state["arrived"] >= N:
            gevent.spawn_later(12, GO.set)  # refill of the limit per account
        if not GO.wait(240) or not ok:
            return
        n, first = 6, 0
        if S == "b":
            n = random.randint(1, 6)
            first = random.randint(0, 10 - n)
        seats = [ROWS[self.i // 20][self.i % 20]] if S == "c" else ROWS[0][first:first + n]
        key = str(uuid.uuid4())
        tries = [gevent.spawn(self.a.hold, seats, self.people[:len(seats)], key)
                 for _ in range(5 if S == "c" else 1)]
        gevent.joinall(tries)
        won = [t.value[1] for t in tries if t.value and t.value[0] in (200, 201)]
        holds = {d["id"] for d in won}
        if S == "c":
            record("holds_per_key", 0, 0, len(holds))
        for seat in (s["seat_id"] for s in (won[0]["seats"] if won else [])):
            record("seat_won", 0, 0, 0, seat)
        for hold in holds:
            gevent.sleep(random.random() * 2)
            pkey = str(uuid.uuid4())
            pays = [gevent.spawn(self.a.pay, hold, pkey) for _ in range(2)]
            gevent.joinall(pays)
            ends = [self.a.settle(*p.value) for p in pays]
            record("final_payment", 0, 0, 0, ends[0], "" if ends[0] == ends[1] else f"different {ends}")

    def sellout(self):
        gevent.sleep(random.random() * 5)
        if not self.admitted():
            if self.told_at_the_door:
                record("told_at_the_door", 0, 0, 0)
            elif self.a.entry.get("ended_reason") == "SOLD_OUT":
                now = time.time()
                record("sold_out_notice", now, (now - (state["sold_at"] or now)) * 1000, 200)
            else:
                record("not_admitted", 0, 0, 0, self.a.entry["status"])
            return
        for _ in range(60):
            if state["sold"] >= CAPACITY:
                break
            if not free:  # everything held: someone may be declined
                gevent.sleep(1)
                continue
            seat = random.choice(free)  # late map: two accounts may choose the same one
            gevent.sleep(random.random())
            status, data = self.a.hold_retry([seat])
            if status not in (200, 201):
                if data.get("code") in ("attempts_exhausted", "invalid_admission_pass"):
                    record("no_attempts", 0, 0, 0)
                    return
                gevent.sleep(2.2)
                continue
            seat = data["seats"][0]["seat_id"]  # with a hold already active, its seat and not the one just asked for
            if seat in free:
                free.remove(seat)
            end = self.a.settle(*self.a.pay(data["id"]))
            for _ in range(60):  # the hold is kept: like the web client, pay it again
                if end not in ("payment_unavailable", "service_unavailable", "cut_answer", "0", "503"):
                    break
                gevent.sleep(4 + random.random() * 2)
                end = self.a.settle(*self.a.pay(data["id"]))
            record("final_payment", 0, 0, 0, end)
            if end == "PAID":
                state["sold"] += 1
                if state["sold"] == CAPACITY:
                    state["sold_at"] = time.time()
                return
            if seat not in free:
                free.append(seat)
            gevent.sleep(2.2)
        self.a.leave()
