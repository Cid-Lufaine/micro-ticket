"""E3 b and d: load while a service fails (run.sh kills it).

600 accounts already admitted hold at 15/s; on an error they repeat with the same key. At the same time, new
accounts try to join the queue.
"""
import uuid

import gevent
from locust import between, task
from locust.exception import StopUser

from common import OUT, ROWS, Account, Base, record

SEATS = [s for r in ROWS for s in r]
N = 600
state = {"next": 0, "ready": 0, "started": False, "done": 0}


class Buyer(Base):
    fixed_count = N

    @task
    def journey(self):
        i = state["next"]
        state["next"] += 1
        a = Account(self.client)
        while a.join()[0] not in (200, 202):
            gevent.sleep(1)
        if a.wait_admitted():
            a.ready()
        state["ready"] += 1
        while state["ready"] < N:
            gevent.sleep(0.5)
        if not state["started"]:
            state["started"] = True
            open(f"{OUT}/loading", "w").close()  # signal for run.sh
        gevent.sleep(3 + i / 15)
        key, first = str(uuid.uuid4()), None
        for attempt in range(30):
            status, data = a.hold([SEATS[i]], key=key, extra=str(attempt))
            if status in (200, 201):
                first = data["id"]
                break
            gevent.sleep(2.2)
        if first is None:
            record("no_hold", 0, 0, status, data.get("code", ""))
        else:
            for _ in range(30):
                gevent.sleep(2.2)
                again = a.hold([SEATS[i]], key=key, name="repeat")
                if again[0] not in (0, 503):
                    break
            record("same_hold", 0, 0, int(again[1].get("id") == first))
        state["done"] += 1
        if state["done"] >= N:
            gevent.spawn_later(1, self.environment.runner.quit)
        raise StopUser()


class Newcomer(Base):
    fixed_count = 5
    wait_time = between(0.8, 1.2)

    @task
    def arrive(self):
        a = Account(self.client)
        if state["started"] and a.join("join new")[0] in (200, 202):
            a.leave()
