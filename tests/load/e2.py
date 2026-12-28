"""E2. Pico de apertura (clase B): unos 10 000 en espera que sondean según poll_after (~1 000/s).

Con la tasa de admisión del stack (50/s) llegan 80 POST /v1/holds/s: cada admitido pide antes, en promedio,
0,6 asientos ya tomados (409, mapa atrasado) y después uno libre (201). La mitad paga (25/s); el resto
cancela y sale. Los primeros 120 s son la subida; el análisis usa la meseta.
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
    """Cada proceso elige entre sus propios asientos: los 409 son solo los buscados."""
    r = environment.runner
    i, n = (r.worker_index, int(os.environ["LOCUST_PROCS"])) if isinstance(r, WorkerRunner) else (0, 1)
    mine = [s for row in ROWS for s in row][i::n]
    random.shuffle(mine)
    free[:] = mine
    if not isinstance(r, MasterRunner):
        gevent.spawn(_lag)


def _lag():
    """Retraso del propio generador: si crece, los tiempos medidos no son del sistema."""
    while True:
        t = time.time()
        gevent.sleep(0.1)
        record("retraso_generador", t, max(0.0, (time.time() - t - 0.1) * 1000), 0)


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
        if wait > 0:  # puede llegar una cuenta más urgente: se vuelve a mirar
            gevent.sleep(min(wait, 0.25))
            return
        a = heapq.heappop(self.heap)[2]
        gevent.spawn(self.send, a)  # carga abierta: una respuesta lenta no retrasa los demás sondeos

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
            taken.remove(seat)  # antes de liberarlo: nadie debe contar con un 409
            a.cancel(data["id"])  # 409 si el pago rechazado ya la cerró
            free.insert(0, seat)
            a.leave()
