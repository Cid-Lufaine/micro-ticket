"""E1. Últimos asientos. SCENARIO = a | b | c | e.

a: 200 cuentas, el mismo bloque de 6.  b: 200 bloques aleatorios sobre 10 asientos.
c: 40 cuentas, cada una 5 veces a la vez con la misma clave.  (d): en a, b y c los ganadores pagan, dos
veces a la vez con la misma clave.  e: 1 500 compradores para 1 000 asientos, hasta agotar.
"""
import os
import random
import uuid

import gevent
from gevent.event import Event
from locust import task
from locust.exception import StopUser

from common import ROWS, Account, Base, record, seed_user

S = os.environ["SCENARIO"]
N = {"a": 200, "b": 200, "c": 40, "e": 1500}[S]
GO = Event()
state = {"next": 0, "arrived": 0, "done": 0, "sold": 0}
free = [s for r in ROWS for s in r]
CAPACITY = len(free)
random.seed(f"{S}{os.environ.get('REP', '1')}")


class Buyer(Base):
    def on_start(self):
        self.i = state["next"]
        state["next"] += 1
        # a-c: el primero de cada grupo de 6 amigos del seed, sin compartir grupos; e: cuentas nuevas.
        group = {"a": 0, "b": 200, "c": 400}.get(S, 0) + self.i
        self.people = [seed_user(group * 6 + m) for m in range(6)]
        self.a = Account(self.client, None if S == "e" else self.people[0])

    def admitted(self):
        while self.a.join()[0] not in (200, 202):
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
            record("sin_admision", 0, 0, 0)
        state["arrived"] += 1
        if state["arrived"] >= N:
            gevent.spawn_later(12, GO.set)  # recarga del límite por cuenta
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
            record("reservas_por_clave", 0, 0, len(holds))
        for seat in (s["seat_id"] for s in (won[0]["seats"] if won else [])):
            record("asiento_ganado", 0, 0, 0, seat)
        for hold in holds:
            gevent.sleep(random.random() * 2)
            pkey = str(uuid.uuid4())
            pays = [gevent.spawn(self.a.pay, hold, pkey) for _ in range(2)]
            gevent.joinall(pays)
            ends = [self.a.settle(*p.value) for p in pays]
            record("pago_final", 0, 0, 0, ends[0], "" if ends[0] == ends[1] else f"distinto {ends}")

    def sellout(self):
        gevent.sleep(random.random() * 5)
        if not self.admitted():
            return
        for _ in range(60):
            if state["sold"] >= CAPACITY:
                break
            if not free:  # todo retenido: alguien puede rechazar
                gevent.sleep(1)
                continue
            seat = random.choice(free)  # mapa con retraso: dos cuentas pueden elegir el mismo
            gevent.sleep(random.random())
            status, data = self.a.hold_retry([seat])
            if status not in (200, 201):
                if data.get("code") in ("attempts_exhausted", "invalid_admission_pass"):
                    record("sin_intentos", 0, 0, 0)
                    return
                gevent.sleep(2.2)
                continue
            if seat in free:
                free.remove(seat)
            end = self.a.settle(*self.a.pay(data["id"]))
            record("pago_final", 0, 0, 0, end)
            if end == "PAID":
                state["sold"] += 1
                return
            free.append(seat)
            gevent.sleep(2.2)
        self.a.leave()
