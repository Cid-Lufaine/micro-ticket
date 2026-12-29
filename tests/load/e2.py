"""E2. Opening peak (class B): about 10,000 waiting, polling as poll_after says (~1,000/s).

With the admission rate of the stack (50/s) 80 POST /v1/holds/s arrive: each admitted user first asks, on average,
for 0.6 seats already taken (409, late map) and then for a free one (201). Half of them pay (25/s); the rest
cancel and leave. The first 120 s are the ramp; the analysis uses the plateau.
"""
import heapq
import itertools
import os
import random
import time

import gevent
from locust import events, task
from locust.runners import MasterRunner, WorkerRunner

from common import ROWS, Account, Base, record

SLOTS = int(os.environ.get("SLOTS", "10"))
CONFLICT = 0.6
taken, free, counter = [], [], itertools.count()


@events.test_start.add_listener
def _seats(environment, **_):
    """Each process chooses among its own seats: the 409 are only the intended ones."""
    r = environment.runner
    i, n = (r.worker_index, int(os.environ["LOCUST_PROCS"])) if isinstance(r, WorkerRunner) else (0, 1)
    mine = [s for row in ROWS for s in row][i::n]
    random.shuffle(mine)
    free[:] = mine
    if not isinstance(r, MasterRunner):
        gevent.spawn(_lag)


def _lag():
    """Delay of the generator itself: if it grows, the measured times are not the system's."""
    while True:
        t = time.time()
        gevent.sleep(0.1)
        record("generator_lag", t, max(0.0, (time.time() - t - 0.1) * 1000), 0)


class Crowd(Base):
    def on_start(self):
        self.heap = []
        for _ in range(SLOTS):
            self.add(time.time() + random.random() * 10)

    def add(self, due):
        heapq.heappush(self.heap, (due, next(counter), Account(self.client)))

    @task
    def step(self):
        wait = self.heap[0][0] - time.time() if self.heap else 0.1
        if wait > 0:  # a more urgent account may arrive: look again
            gevent.sleep(min(wait, 0.25))
            return
        a = heapq.heappop(self.heap)[2]
        gevent.spawn(self.send, a)  # open load: a slow answer does not delay the other polls

    def send(self, a):
        status, _ = a.join() if a.entry is None else a.poll()
        if status not in (200, 202):
            heapq.heappush(self.heap, (time.time() + 5, next(counter), a))
        elif a.entry["status"] == "WAITING":
            wait = a.entry.get("poll_after", 2) * random.uniform(0.95, 1.05)
            heapq.heappush(self.heap, (time.time() + wait, next(counter), a))
        else:
            if a.entry["status"] == "ADMITTED":
                gevent.spawn(self.buy, a)
            self.add(time.time() + random.random())

    def buy(self, a):
        gevent.sleep(random.uniform(1, 5))
        if random.random() < CONFLICT and taken:
            a.hold_retry([random.choice(taken)])
            gevent.sleep(random.uniform(1, 2))
        if not free:
            a.leave()
            return
        seat = free.pop()
        status, data = a.hold_retry([seat])
        if status not in (200, 201):
            free.insert(0, seat)
            a.leave()
            return
        taken.append(seat)
        gevent.sleep(random.uniform(1, 5))
        sold = random.random() < 0.5 and a.settle(*a.pay(data["id"])) == "PAID"
        if not sold:
            taken.remove(seat)  # before freeing it: nobody may expect a 409
            a.cancel(data["id"])  # 409 if the declined payment already closed it
            free.insert(0, seat)
            a.leave()
