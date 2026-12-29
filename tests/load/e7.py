"""E7 and the catalogue phase of E2. 1,000 availability queries per second (M1, M4) while seats change (M7).

One changer per zone: it is the only one that touches the zone, so the number of free seats it expects is exact. After each
hold or cancellation it asks for the availability every 0.25 s until four answers in a row show the change: there are several
instances, and one may still answer the old value. "age_s" goes from the answer of the change to the first of those four, so
it includes up to 0.25 s of the query itself.
"""
import json
import os
import random
import time

import gevent
from locust import constant_throughput, task

from common import ID, OUT, ROWS, Account, Base, record

PATH = f"/v1/events/{ID}/availability"
RATE = int(os.environ.get("RATE", "1000"))
CHANGERS = int(os.environ.get("CHANGERS", "4"))  # 0 in E3c: only queries
zones = {}
for row in ROWS:
    zones.setdefault(row[0].split("-")[0], []).extend(row)


def claim() -> str:
    """A zone nobody else has taken, also between Locust processes."""
    for zone in sorted(zones):
        try:
            os.close(os.open(f"{OUT}/changer-{zone}", os.O_CREAT | os.O_EXCL))
            return zone
        except FileExistsError:
            continue
    raise RuntimeError("more changers than zones")


def available(user, name):
    start, t = time.time(), time.perf_counter()
    with user.client.get(PATH, name=name, catch_response=True) as r:
        r.success()
        record(name, start, (time.perf_counter() - t) * 1000, r.status_code)
        return json.loads(r.text)["zones"] if r.status_code == 200 else []


class Reader(Base):
    fixed_count = RATE // 2
    wait_time = constant_throughput(2)

    @task
    def look(self):
        available(self, "availability")


class Changer(Base):
    abstract = CHANGERS == 0
    fixed_count = min(CHANGERS, len(zones))

    def on_start(self):
        self.zone, self.total = claim(), None
        gevent.sleep(5)

    def free(self):
        return next((z["available"] for z in available(self, "watch") if z["zone_id"] == self.zone), None)

    def reflected(self, expected, kind):
        start, first, seen = time.time(), 0.0, 0
        while time.time() - start < 30:
            if self.free() == expected:
                seen += 1
                first = first if seen > 1 else time.time()
                if seen == 4:
                    record("age_s", 0, (first - start) * 1000, 200, kind)
                    return
            else:
                seen = 0
            gevent.sleep(0.25)
        record("age_s", 0, 30_000, 0, kind)

    @task
    def change(self):
        a = Account(self.client)
        if a.join()[0] not in (200, 202) or not a.wait_admitted():
            gevent.sleep(1)
            return
        self.total = self.total or self.free()  # every seat of the zone is free at the start
        status, hold = a.hold_retry([random.choice(zones[self.zone])])
        if self.total is None or status != 201:
            record("change", 0, 0, status, hold.get("code", ""))
            return
        self.reflected(self.total - 1, "hold")
        if a.cancel(hold["id"])[0] in (200, 204):
            self.reflected(self.total, "cancel")
        a.leave()
