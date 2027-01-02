import asyncio
import json
import os
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from itertools import cycle
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from sqlalchemy import text

import app as package
from app.api import install_api
from app.availability import AvailabilityPublisher
from app.breaker import Breaker
from app.checkout import CheckoutService
from app.handlers import make_handlers
from app.beneficiaries import BeneficiaryService
from app.holds import HoldService
from app.sales import SalesService
from app.seatmap import SeatMapService
from app.payments import PaymentClient
from app.reconciler import Reconciler
from app.settings import Settings
from app.sweeper import Sweeper
from app.tickets import TicketService
from ticketguard_common.app import create_app
from ticketguard_common.db import install_db_error_handlers, make_engine, make_sessions, upgrade
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import SqlProcessor
from ticketguard_common.testing import user_token

URL = os.environ["TEST_DB_URL"]
SECRET = os.environ["SERVICE_TOKEN_SECRET"]
PSP = "http://psp-sim:8000"
METHOD = {"type": "simulated_card", "token": "tok_ok"}
SCHEMAS = {p.name: json.loads(p.read_text(encoding="utf-8"))
           for p in Path("/contracts/events").glob("*.json")}
REGISTRY = Registry().with_resources(
    (s["$id"], Resource.from_contents(s)) for s in SCHEMAS.values())


def validate(message):
    Draft202012Validator(SCHEMAS[f"{message['type']}.v1.schema.json"], registry=REGISTRY,
                         format_checker=FormatChecker()).validate(message)


def uid():
    return str(uuid.uuid4())


def new_pass():
    return secrets.token_urlsafe(16)


def z(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


@pytest.fixture(scope="session", autouse=True)
def schema():
    upgrade(Path(package.__file__).parent / "migrations", URL)


class Event:
    """An event published and on sale, served by two instances of the service."""

    def __init__(self, instances, sessions, settings):
        self.id, self.sessions, self.settings = uid(), sessions, settings
        self.clients = instances
        self._next = cycle(instances)
        self.opens = datetime.now(UTC)

    async def consume(self, kind, data, *, at=None, message=None, producer="catalog-service"):
        envelope = Envelope(event_id=message or uuid.uuid4(), type=kind, producer=producer,
                            data=data, **({"occurred_at": at} if at else {}))
        validate(json.loads(envelope.model_dump_json()))
        return await SqlProcessor("t", self.sessions).process(envelope, make_handlers(3)[kind])

    async def publish(self, rows=4, seats=25, zones=1, **kwargs):
        return await self.consume("event.published", {
            "event_id": self.id, "owner_id": uid(), "venue_id": uid(),
            "sale_opens_at": z(self.opens), "starts_at": z(self.opens + timedelta(days=30)),
            "zones": [{"zone_id": f"Z{n}", "price": {"amount_minor": 1000, "currency": "MXN"},
                       "rows": [{"row_id": f"Z{n}-R{r}", "seats": [
                           {"seat_id": f"Z{n}-R{r}-S{s:02}", "number": s}
                           for s in range(1, seats + 1)]} for r in range(1, rows + 1)]}
                      for n in range(1, zones + 1)]}, **kwargs)

    async def status(self, status="ON_SALE", **kwargs):
        return await self.consume("event.status_changed", {
            "event_id": self.id, "status": status, "sale_opens_at": z(self.opens)}, **kwargs)

    async def admit(self, user, pass_id=None, inactive_in=600.0):
        pass_id = pass_id or new_pass()
        await self.consume("admission.granted", {
            "event_id": self.id, "user_id": user, "pass_id": pass_id,
            "inactive_expires_at": z(datetime.now(UTC) + timedelta(seconds=inactive_in))},
            producer="queue-service")
        return pass_id

    async def end(self, user, pass_id, reason="LEFT"):
        await self.consume("admission.ended", {
            "event_id": self.id, "user_id": user, "pass_id": pass_id, "reason": reason},
            producer="queue-service")

    async def befriend(self, a, b, hours=720, kind="created", **kwargs):
        await self.consume(f"friendship.{kind}", {
            "user_id": a, "friend_id": b,
            "since": z(self.opens - timedelta(hours=hours))}, producer="profile-service", **kwargs)

    async def check_identity(self, user, done=True, **kwargs):
        await self.consume("user.identity_changed", {"user_id": user, "identity_verified": done},
                           producer="auth-service", **kwargs)

    async def buyers(self, n, friends=0):
        """Admitted buyers, each with their own friends: [(user, pass, people)]."""
        async def one():
            user = uid()
            people = [user] + [uid() for _ in range(friends)]
            for f in people[1:]:
                await self.befriend(user, f)
                await self.check_identity(f)
            return user, await self.admit(user), people

        out = []
        for start in range(0, n, 10):
            out += await asyncio.gather(*(one() for _ in range(min(10, n - start))))
        return out

    def headers(self, user, key=None, pass_id=None, event=None, verified=True):
        token = user_token(user, verified=verified)
        h = {"Authorization": f"Bearer {token}", "X-Event-ID": event or self.id}
        if pass_id:
            h["X-Admission-Pass"] = pass_id
        if key:
            h["Idempotency-Key"] = key
        return h

    async def hold(self, user, pass_id, seats, people=None, key=None, header=None, event=None):
        people = people or [user]
        body = {"event_id": event or self.id, "seats": [
            {"seat_id": s, "beneficiary_id": p} for s, p in zip(seats, people, strict=True)]}
        return await next(self._next).post(
            "/v1/holds", json=body, headers=self.headers(user, key or uid(), pass_id, header))

    async def get(self, user, hold_id, **kwargs):
        return await next(self._next).get(f"/v1/holds/{hold_id}",
                                          headers=self.headers(user, **kwargs))

    async def list(self, user, **params):
        return await next(self._next).get("/v1/holds", headers=self.headers(user),
                                          params={"event_id": self.id, **params})

    async def cancel(self, user, hold_id, **kwargs):
        return await next(self._next).delete(f"/v1/holds/{hold_id}",
                                             headers=self.headers(user, **kwargs))

    async def rows(self, sql, **args):
        async with self.sessions.begin() as session:
            result = await session.execute(text(sql), {"e": self.id, **args})
            return [tuple(r) for r in result] if result.returns_rows else []

    async def seats(self, status):
        return {s for s, in await self.rows(
            "SELECT seat_id FROM seats WHERE event_id = :e AND status = :s", s=status)}

    async def outbox(self, kind):
        rows = await self.rows(
            "SELECT envelope FROM outbox WHERE type = :k "
            "AND envelope->'data'->>'event_id' = :e2 ORDER BY id", k=kind, e2=self.id)
        for m, in rows:
            validate(m)
        return [m["data"] for m, in rows]

    async def expire(self, hold_id):
        await self.rows("UPDATE reservations SET expires_at = clock_timestamp() WHERE id = :id",
                        id=hold_id)

    @property
    def sweeper(self):
        return Sweeper(self.sessions, self.settings)

    @property
    def availability(self):
        return AvailabilityPublisher(self.sessions, self.settings)

    # --- Payment ---

    async def held(self, seats, friends=0):
        """Admitted buyer with a hold: (user, pass, people, id)."""
        [(user, pass_id, people)] = await self.buyers(1, friends)
        r = await self.hold(user, pass_id, seats, people)
        assert r.status_code == 201, r.text
        return user, pass_id, people, r.json()["id"]

    async def pay(self, user, hold_id, key=None, method=None, client=None, **kwargs):
        return await (client or next(self._next)).post(
            f"/v1/holds/{hold_id}/checkout", json={"payment_method": method or METHOD},
            headers=self.headers(user, key or uid(), **kwargs))

    async def order(self, user, order_id, **kwargs):
        return await next(self._next).get(f"/v1/orders/{order_id}",
                                          headers=self.headers(user, **kwargs))

    async def order_of(self, hold_id):
        [(order_id,)] = await self.rows(
            "SELECT id FROM orders WHERE reservation_id = :h", h=hold_id)
        return str(order_id)

    async def tickets(self, user, **params):
        return await next(self._next).get("/v1/tickets", headers=self.headers(user), params=params)

    async def completed(self, order_id, status="SUCCEEDED", failure=None, payment=None, **kwargs):
        return await self.consume("payment.completed", {
            "payment_id": payment or uid(), "order_id": order_id, "status": status,
            "failure_code": failure}, producer="payment-service", **kwargs)

    async def due(self, order_id):
        """Brings forward the next query of the reconciler."""
        await self.rows("UPDATE orders SET next_check_at = clock_timestamp() WHERE id = :o",
                        o=order_id)

    async def status_of(self, hold_id):
        """(reservation, reason, order, refund, attempts)."""
        [row] = await self.rows(
            "SELECT r.status, r.close_reason, o.status, o.refund_status, coalesce(a.count, 0) "
            "FROM reservations r LEFT JOIN orders o ON o.reservation_id = r.id "
            "LEFT JOIN attempts a ON a.pass_id = r.pass_id WHERE r.id = :h", h=hold_id)
        return row

    async def payment(self, order_id):
        """The real payment, according to payment-service: (id, status) or None."""
        client = PaymentClient(Settings(database_url=URL, rabbitmq_url="amqp://x",
                                        service_token_secret=SECRET))
        found = await client.find(uuid.UUID(order_id))
        await client.close()
        return found

    @property
    def reconciler(self):
        return Reconciler(self.sessions, self.payments, self.settings)


class PspControl:
    def __init__(self, client):
        self._client = client

    async def __call__(self, **faults):
        r = await self._client.post("/psp/admin/faults", json=faults)
        assert r.status_code == 200, r.text


@pytest.fixture
async def psp():
    """Real psp-sim: approves everything without delay, unless the test injects failures."""
    async with httpx.AsyncClient(base_url=PSP) as client:
        control = PspControl(client)
        normal = {"mode": "normal", "approval_rate": 1, "delay_min_ms": 0, "delay_max_ms": 0}
        await control(**normal)
        yield control
        await control(**normal)


@pytest.fixture
async def black_hole():
    """A payment that accepts the connection and never answers."""
    tasks = []

    async def hang(_reader, _writer):
        tasks.append(asyncio.current_task())
        await asyncio.Event().wait()

    server = await asyncio.start_server(hang, "127.0.0.1", 0)
    yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    server.close()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.fixture
async def make():
    closing = []

    async def build(selling=True, **overrides):
        settings = Settings(database_url=URL, rabbitmq_url="amqp://x", service_token_secret=SECRET,
                            **overrides)
        instances = []
        for _ in range(2):
            engine = make_engine(URL, pool_size=settings.db_pool_api, pre_ping=False)  # as main.py
            app = create_app("reservation-service", log_level="WARNING")
            install_db_error_handlers(app)
            payments, s = PaymentClient(settings), make_sessions(engine)
            closing.append(payments.close)
            breaker = Breaker(settings.breaker_failures, settings.breaker_window_sec,
                              settings.breaker_open_sec)
            install_api(app, HoldService(s, settings),
                        CheckoutService(s, payments, breaker, settings), TicketService(s),
                        SeatMapService(s, settings.seat_map_cache_sec), BeneficiaryService(s),
                        SalesService(s))
            client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://x",
                                       timeout=30)
            instances.append(client)
            closing.extend([client.aclose, engine.dispose])
        engine = make_engine(URL, pool_size=20)
        closing.append(engine.dispose)
        event = Event(instances, make_sessions(engine), settings)
        # The background tasks always talk to the real payment-service.
        event.payments = PaymentClient(settings.model_copy(
            update={"payment_url": Settings.model_fields["payment_url"].default}))
        closing.append(event.payments.close)
        if selling:
            await event.publish()
            await event.status()
        return event

    yield build
    for close in closing:
        await close()


def _violations(url):
    import sqlalchemy as sa
    engine = sa.create_engine(url)
    with engine.connect() as conn:
        rows = conn.execute(sa.text(
            Path("/invariants/holds.sql").read_text(encoding="utf-8"))).all()
    engine.dispose()
    return rows


@pytest.fixture(autouse=True)
def invariants(schema):
    """Every test ends with the invariants intact."""
    yield
    assert _violations(URL) == []
