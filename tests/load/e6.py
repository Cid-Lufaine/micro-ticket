"""E6. Retención de 30 s (HOLD_DURATION_SEC, la fija run.sh) sin pagar.

Otra cuenta intenta el asiento desde que vence. Después recibe 3 pagos rechazados (psp-sim con
aprobación 0), pierde el pase y vuelve a entrar con una entrada nueva.
"""
import time
from datetime import datetime

import gevent
from locust import task
from locust.exception import StopUser

from common import ROWS, Account, Base, record

SEATS = [s for r in ROWS for s in r]
N = 100
PAUSE = 2.2  # límite por cuenta de POST /v1/holds
state = {"next": 0, "done": 0}


class Pair(Base):
    @task
    def journey(self):
        i = state["next"]
        state["next"] += 1
        try:
            self.pair(SEATS[i])
        finally:
            state["done"] += 1
            if state["done"] >= N:
                gevent.spawn_later(1, self.environment.runner.quit)
        raise StopUser()

    def enter(self):
        a = Account(self.client)
        while a.join()[0] not in (200, 202):
            gevent.sleep(1)
        return a if a.wait_admitted() and a.ready() else None

    def pair(self, seat):
        owner, late = self.enter(), self.enter()
        status, data = owner.hold([seat]) if owner else (0, {})
        if late is None or status != 201:
            record("pareja_fallida", 0, 0, status)
            return
        expires = datetime.fromisoformat(data["expires_at"]).timestamp()
        gevent.sleep(max(0.0, expires - time.time() - 3))
        record("antes_de_vencer", 0, 0, late.hold([seat], name="antes de vencer")[0])
        gevent.sleep(max(0.0, expires - time.time()))
        while True:
            status, data = late.hold([seat], name="tras vencer")
            delay = time.time() - expires
            if status == 201 or delay > 20:
                break
            gevent.sleep(1.2)
        record("liberacion_s", expires, delay * 1000, status)
        left = []
        for n in range(3):
            if n:
                gevent.sleep(PAUSE)
                status, data = late.hold([seat])
            left.append(late.pay(data.get("id"))[1].get("attempts_left"))
        gevent.sleep(PAUSE)
        code = late.hold([seat])[1].get("code")
        old, end = late.entry["entry_id"], time.time() + 15
        while time.time() < end and late.poll()[1].get("status") != "DONE":
            gevent.sleep(1)
        final = (late.entry["status"], late.entry.get("ended_reason"))
        late.join("reingreso")
        ok = (left == [2, 1, 0] and code == "attempts_exhausted"
              and final == ("DONE", "ATTEMPTS_EXHAUSTED") and late.entry["entry_id"] != old)
        record("intentos_ok", 0, 0, int(ok), "", "" if ok else f"{left} {code} {final}")
