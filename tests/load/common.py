"""Base of the scenarios: accounts, API calls through Traefik and a record of each request.

Each account is used little (IMP-26): a 429 is an error of the generator and appears in the summary.
"""
import csv
import hashlib
import json
import os
import time
import uuid

import gevent
from geventhttpclient.response import HTTPParseError
from locust import FastHttpUser, events

from token_stub import make_token

OUT = os.environ.get("OUT", "/load/results/manual")
with open("/load/results/run/event.json") as f:
    EVENT = json.load(f)
ID, ROWS = EVENT["event_id"], EVENT["rows"]
QUEUE = f"/v1/queues/{ID}/entries"
os.makedirs(OUT, exist_ok=True)
_file = None


def record(name, start, ms, status, code="", extra=""):
    """One line per request; each Locust process writes its own file."""
    global _file
    if _file is None:
        _file = open(f"{OUT}/requests-{os.getpid()}.csv", "a", buffering=1, newline="")
    csv.writer(_file).writerow([name, f"{start:.3f}", f"{ms:.1f}", status, code, extra])


@events.quitting.add_listener
def _flush(**_):
    if _file:
        _file.flush()


def seed_user(n: int) -> str:
    digest = hashlib.sha256(f"ticketguard:user-{n + 1:04}".encode()).digest()
    return str(uuid.UUID(bytes=digest[:16], version=4))


class Account:
    """A user: their entry in the queue and their calls. Several accounts share an HTTP client."""

    def __init__(self, client, user=None):
        self.client, self.user = client, user or str(uuid.uuid4())
        self.auth = {"Authorization": f"Bearer {make_token(self.user)}"}
        self.entry = None

    def call(self, *args, **kwargs):
        """An answer cut halfway counts as no answer (status 0)."""
        start = time.time()
        try:
            return self._call(*args, **kwargs)
        except (HTTPParseError, OSError, AttributeError):
            record(args[0], start, (time.time() - start) * 1000, 0, "cut_answer")
            return 0, {}

    def _call(self, name, method, path, body=None, headers=None, extra=""):
        start, t = time.time(), time.perf_counter()
        with self.client.request(method, path, json=body, name=name, catch_response=True,
                                 headers={**self.auth, "X-Event-ID": ID, **(headers or {})}) as r:
            ms = (time.perf_counter() - t) * 1000
            try:
                data = r.json() if r.content else {}
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            code = data.get("code", "")
            # 4xx and 503 queue_full are expected results; they are counted in the analysis.
            if r.status_code in (0, 429) or r.status_code >= 500 and code != "queue_full":
                r.failure(f"{r.status_code} {code}")
            else:
                r.success()
            status = r.status_code
        record(name, start, ms, status, code, extra)
        return status, data

    def join(self, name="join"):
        status, data = self.call(name, "POST", QUEUE)
        if status in (200, 202):
            self.entry = data
        return status, data

    def poll(self):
        status, data = self.call("poll", "GET", f"{QUEUE}/{self.entry['entry_id']}")
        if status == 200:
            self.entry = data
        return status, data

    def leave(self):
        return self.call("leave", "DELETE", f"{QUEUE}/{self.entry['entry_id']}")

    def wait_admitted(self, limit=180):
        end = time.time() + limit
        while self.entry["status"] == "WAITING" and time.time() < end:
            gevent.sleep(self.entry.get("poll_after", 2))
            self.poll()
        return self.entry["status"] == "ADMITTED"

    def hold(self, seats, people=None, key=None, name="hold", extra=""):
        body = {"event_id": ID, "seats": [
            {"seat_id": s, "beneficiary_id": p}
            for s, p in zip(seats, [self.user] if people is None else people, strict=True)]}
        return self.call(name, "POST", "/v1/holds", body, {
            "Idempotency-Key": key or str(uuid.uuid4()),
            "X-Admission-Pass": self.entry.get("admission_pass", "x" * 22)}, extra)

    def ready(self):
        """Probe without seats: waits until reservation knows the pass."""
        for _ in range(20):
            _, data = self.hold([], [], name="probe")
            if data.get("code") == "seats_not_contiguous":
                return True
            gevent.sleep(1.5)
        return False

    def hold_retry(self, seats):
        """Repeats while the pass has not reached reservation (the contract asks to wait 1 s)."""
        for _ in range(8):
            status, data = self.hold(seats)
            if data.get("code") != "admission_not_ready":
                break
            gevent.sleep(1.2)
        return status, data

    def cancel(self, hold):
        return self.call("cancel", "DELETE", f"/v1/holds/{hold}")

    def pay(self, hold, key=None):
        return self.call("pay", "POST", f"/v1/holds/{hold}/checkout",
                         {"payment_method": {"type": "simulated_card", "token": "tok_ok"}},
                         {"Idempotency-Key": key or str(uuid.uuid4())})

    def settle(self, status, data):
        """Final result of a checkout. Follows the order if it was left uncertain."""
        if status == 402:
            return "declined"
        if status not in (200, 202):
            return data.get("code") or str(status)
        order, state, end = data["order_id"], data["status"], time.time() + 130
        while state in ("PENDING_PAYMENT", "PAYMENT_UNCERTAIN") and time.time() < end:
            gevent.sleep(5)
            state = self.call("order", "GET", f"/v1/orders/{order}")[1].get("status", state)
        return "declined" if state == "PAYMENT_FAILED" else state


class Base(FastHttpUser):
    abstract = True
    host = os.environ.get("TARGET", "https://traefik")
    insecure = True
    concurrency = 50
    connection_timeout = 5
    network_timeout = 10
    max_retries = 0
