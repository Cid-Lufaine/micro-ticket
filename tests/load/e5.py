"""E5. Traffic while a service is updated and rolled back (scripts/upgrade_rollback.sh).

50 readers make 100 catalogue requests per second; 20 buyers go through the whole purchase, each with new accounts
and with several seconds between hold and payment, so that some holds are always in progress during each change.
"""
import itertools
import random
import time

import gevent
from locust import constant_throughput, task

from common import ROWS, Account, Base, record

seats = itertools.chain.from_iterable(ROWS)


class Reader(Base):
    fixed_count = 50
    wait_time = constant_throughput(2)
    events = []

    def get(self, name, path):
        start, t = time.time(), time.perf_counter()
        extra = ""
        with self.client.get(path, name=name, catch_response=True) as r:
            r.success()
            if name == "event" and r.status_code == 200:
                extra = "city_name" if "city_name" in r.json() else "no city_name"
            record(name, start, (time.perf_counter() - t) * 1000, r.status_code, "", extra)
            return r

    @task
    def browse(self):
        if not self.events:
            self.events += [e["id"] for e in self.get("events", "/v1/events?limit=20").json()["items"]]
            return
        event = random.choice(self.events)
        name, path = random.choice((("events", "/v1/events?limit=20"), ("event", f"/v1/events/{event}"),
                                    ("availability", f"/v1/events/{event}/availability")))
        self.get(name, path)


class Buyer(Base):
    fixed_count = 20

    @task
    def buy(self):
        a = Account(self.client)
        a.join()
        if a.entry is None or not a.wait_admitted():
            gevent.sleep(1)
            return
        status, hold = a.hold_retry([next(seats)])
        if status != 201:
            record("purchase", 0, 0, status, "NOT_HELD")
            return
        gevent.sleep(random.uniform(3, 9))
        status, data = a.call("hold", "GET", f"/v1/holds/{hold['id']}")
        if status == 200:
            record("purchase", 0, 0, 200, a.settle(*a.pay(hold["id"])))
        else:
            record("purchase", 0, 0, status, "HOLD_LOST")
