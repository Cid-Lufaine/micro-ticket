"""M20: p95 de POST /v1/auth/login ≤ 500 ms a 20 inicios de sesión/s (Argon2id real, por Traefik).

Antes de la carga registra ACCOUNTS cuentas nuevas (no se miden). Después, USERS usuarios a 0,5 logins/s
cada uno: 40 × 0,5 = 20/s. Cada cuenta inicia sesión unas 6 veces por minuto, bajo el límite de 30 (IMP-39).
"""
import csv
import itertools
import os
import time

import gevent
import requests
import urllib3
from gevent.event import Event
from gevent.pool import Pool
from locust import FastHttpUser, constant_throughput, events, task

OUT = os.environ.get("OUT", "/load/results/manual")
HOST = os.environ.get("TARGET", "https://traefik")
ACCOUNTS = int(os.environ.get("ACCOUNTS", "200"))
PASSWORD = "contraseña-de-carga"
RUN = os.environ.get("RUN", str(int(time.time())))
EMAILS = [f"carga-{RUN}-{i:04}@ticketguard.test" for i in range(ACCOUNTS)]
READY = Event()
turn = itertools.count()
os.makedirs(OUT, exist_ok=True)
_file = open(f"{OUT}/requests-{os.getpid()}.csv", "a", buffering=1, newline="")
urllib3.disable_warnings()


def record(name, start, ms, status, code=""):
    csv.writer(_file).writerow([name, f"{start:.3f}", f"{ms:.1f}", status, code, ""])


@events.test_start.add_listener
def _register(**_):
    def one(address):
        r = requests.post(f"{HOST}/v1/auth/register", json={"email": address, "password": PASSWORD},
                          verify=False, timeout=30)
        if r.status_code not in (201, 409):
            raise RuntimeError(f"registro {r.status_code} {r.text[:200]}")

    def run():
        Pool(8).map(one, EMAILS)
        print(f"{len(EMAILS)} cuentas registradas", flush=True)
        READY.set()

    gevent.spawn(run)


class Login(FastHttpUser):
    host = HOST
    insecure = True
    connection_timeout = 5
    network_timeout = 10
    max_retries = 0
    wait_time = constant_throughput(0.5)

    def on_start(self):
        READY.wait()

    @task
    def login(self):
        address = EMAILS[next(turn) % len(EMAILS)]
        start, t = time.time(), time.perf_counter()
        with self.client.post("/v1/auth/login", json={"email": address, "password": PASSWORD},
                              name="login", catch_response=True) as r:
            ms = (time.perf_counter() - t) * 1000
            code = ""
            if r.status_code != 200:
                try:
                    code = r.json().get("code", "")
                except ValueError:
                    pass
                r.failure(f"{r.status_code} {code}")
            record("login", start, ms, r.status_code, code)
