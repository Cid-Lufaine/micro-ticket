"""Cobro, consulta, resolución y reembolso contra PostgreSQL y psp-sim reales."""
import asyncio
import json
import os
import time
import uuid
from collections import Counter
from pathlib import Path

import app as package
import httpx
import pytest
from app.api import install_api
from app.payments import PaymentService
from app.psp import Psp
from app.settings import Settings
from app.topology import QUEUE
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from sqlalchemy import text

from ticketguard_common.app import create_app
from ticketguard_common.auth import issue_service_token
from ticketguard_common.db import install_db_error_handlers, make_engine, make_sessions, upgrade
from ticketguard_common.messaging.consumer import PermanentError
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import SqlProcessor

URL, PSP, SECRET = os.environ["TEST_DB_URL"], "http://psp-sim:8000", "s" * 40
SCHEMAS = [json.loads(p.read_text(encoding="utf-8"))
           for p in Path("/contracts/events").glob("*.json")]
REGISTRY = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in SCHEMAS)
VALIDATORS = {s["title"]: Draft202012Validator(s, registry=REGISTRY, format_checker=FormatChecker())
              for s in SCHEMAS}
VALIDATOR = VALIDATORS["payment.completed"]


def uid():
    return str(uuid.uuid4())


def token(scope="payments:write", secret=SECRET, audience="payment-service"):
    return {"Authorization": "Bearer " + issue_service_token(
        secret, issuer="reservation-service", audience=audience, scope=scope)}


@pytest.fixture(scope="session", autouse=True)
def schema():
    upgrade(Path(package.__file__).parent / "migrations", URL)


class Api:
    def __init__(self, http, service, sessions):
        self.http, self.service, self.sessions = http, service, sessions

    async def charge(self, order, amount=1000, key=None, headers=None, tok="tok"):
        return await self.http.post(
            "/internal/v1/payments", headers={**(headers or token()), "Idempotency-Key": key or order},
            json={"order_id": order, "amount": {"amount_minor": amount, "currency": "MXN"},
                  "payment_method": {"type": "simulated_card", "token": tok}})

    async def find(self, order):
        return await self.http.get("/internal/v1/payments", headers=token(),
                                   params={"idempotency_key": order})

    async def refund(self, payment):
        return await self.http.post(f"/internal/v1/payments/{payment}/refunds", headers=token())

    async def rows(self, sql, **args):
        async with self.sessions.begin() as s:
            r = await s.execute(text(sql), args)
            return r.all() if r.returns_rows else []

    async def events(self, order):
        rows = await self.rows("SELECT envelope FROM outbox "
                               "WHERE envelope->'data'->>'order_id' = :o", o=order)
        for r in rows:
            VALIDATOR.validate(r.envelope)
        return [r.envelope["data"] for r in rows]

    async def resolve_now(self, order):
        await self.rows("UPDATE payments SET next_check_at = clock_timestamp() "
                        "WHERE order_id = :o", o=order)
        await self.service.resolve()


@pytest.fixture
async def make():
    closing = []

    async def build(psp_url=PSP, **overrides):
        s = Settings(database_url=URL, rabbitmq_url="amqp://x", service_token_secret=SECRET,
                     psp_url=psp_url, **overrides)
        engine = make_engine(URL, pool_size=10)
        psp = Psp(s.psp_url, s.psp_timeout_sec)
        service = PaymentService(make_sessions(engine), psp, s)
        app = create_app("payment-service", log_level="WARNING")
        install_db_error_handlers(app)
        install_api(app, service, SECRET)
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://x", timeout=30)
        closing.extend([http.aclose, psp.close, engine.dispose])
        return Api(http, service, make_sessions(engine))

    yield build
    for c in closing:
        await c()


@pytest.fixture
async def psp():
    normal = {"mode": "normal", "approval_rate": 1, "delay_min_ms": 0, "delay_max_ms": 0}
    async with httpx.AsyncClient(base_url=PSP, timeout=30) as http:
        async def faults(**values):
            r = await http.post("/psp/admin/faults", json=values)
            return r
        faults.http = http
        await faults(**normal)
        yield faults
        await faults(**normal)


async def test_aprobado_rechazado_y_consulta(make, psp):
    api = await make()
    order = uid()
    r = await api.charge(order)
    assert r.status_code == 201 and r.json()["status"] == "SUCCEEDED"
    assert r.json()["failure_code"] is None
    assert (await api.find(order)).json() == r.json()
    got = await api.http.get(f"/internal/v1/payments/{r.json()['id']}", headers=token())
    assert got.json() == r.json()
    assert await api.events(order) == [{"payment_id": r.json()["id"], "order_id": order,
                                        "status": "SUCCEEDED", "failure_code": None}]
    await psp(approval_rate=0)
    order = uid()
    r = await api.charge(order)
    assert (r.json()["status"], r.json()["failure_code"]) == ("FAILED", "declined")
    assert (await api.events(order))[0]["failure_code"] == "declined"
    assert (await api.find(uid())).status_code == 404


async def test_clave_unica_por_orden(make, psp):
    await psp(delay_min_ms=200, delay_max_ms=200)
    api, order = await make(), uid()
    got = await asyncio.gather(*(api.charge(order) for _ in range(20)))
    assert Counter(r.status_code for r in got) == {201: 1, 200: 19}
    assert len({r.json()["id"] for r in got}) == 1
    assert all(("idempotent-replayed" in r.headers) == (r.status_code == 200) for r in got)
    assert len(await api.events(order)) == 1
    again = await api.charge(order)
    assert again.status_code == 200 and again.json()["status"] == "SUCCEEDED"
    for r in (await api.charge(order, amount=2000), await api.charge(order, tok="otro")):
        assert r.status_code == 422 and r.json()["code"] == "idempotency_key_reuse"
    r = await api.charge(uid(), key=uid())
    assert r.status_code == 422 and r.json()["code"] == "validation_error"


async def test_token_de_servicio(make, psp):
    api = await make()
    for headers, status, code in (
            ({"Authorization": "Bearer x"}, 401, "unauthorized"),
            (token(secret="z" * 40), 401, "unauthorized"),
            (token(audience="otro"), 401, "unauthorized"),
            (token(scope="payments:read"), 403, "insufficient_scope")):
        r = await api.charge(uid(), headers=headers)
        assert (r.status_code, r.json()["code"]) == (status, code)
    r = await api.http.post("/internal/v1/payments", headers=token(), json={})
    assert r.status_code == 400 and r.json()["code"] == "missing_header"


async def test_pasarela_lenta_queda_pending_y_se_resuelve(make, psp):
    await psp(mode="slow", delay_min_ms=1600, delay_max_ms=1600)
    api, order = await make(), uid()
    start = time.monotonic()
    r = await api.charge(order)
    assert time.monotonic() - start < 1.2  # cabe en el timeout de reservation
    assert r.status_code == 201 and r.json()["status"] == "PENDING"
    await api.resolve_now(order)
    assert (await api.find(order)).json()["status"] == "PENDING"  # sigue procesando
    assert (await api.charge(order)).json()["status"] == "PENDING"  # la repetición no cobra
    assert (await api.refund(r.json()["id"])).json()["code"] == "invalid_transition"
    await asyncio.sleep(1)
    await api.resolve_now(order)
    await api.resolve_now(order)
    assert (await api.find(order)).json()["status"] == "SUCCEEDED"
    assert len(await api.events(order)) == 1


async def test_pasarela_caida_es_fallo_definitivo_sin_cobro(make, psp):
    await psp(mode="down")
    api, order = await make(), uid()
    r = await api.charge(order)
    assert (r.json()["status"], r.json()["failure_code"]) == ("FAILED", "psp_timeout")
    assert (await psp.http.get(f"/psp/charges/{r.json()['id']}")).status_code == 503
    await psp(mode="normal")
    assert (await psp.http.get(f"/psp/charges/{r.json()['id']}")).status_code == 404
    api = await make(psp_url="http://127.0.0.1:9")
    assert (await api.charge(uid())).json()["failure_code"] == "psp_timeout"


async def test_caida_antes_de_llamar_a_la_pasarela(make, psp):
    """PENDING sin cobro en la pasarela: el 404 solo es definitivo pasado un margen."""
    api, order = await make(), uid()
    await api.rows("INSERT INTO payments (id, order_id, request_hash, amount_minor, "
                   "correlation_id, next_check_at) VALUES (gen_random_uuid(), :o, 'h', 1, 'c', "
                   "clock_timestamp())", o=order)
    await api.resolve_now(order)
    assert (await api.find(order)).json()["status"] == "PENDING"
    await api.rows("UPDATE payments SET created_at = now() - interval '1 min' "
                   "WHERE order_id = :o", o=order)
    await psp(mode="down")  # una pasarela caída no dice que no hubo cobro
    await api.resolve_now(order)
    assert (await api.find(order)).json()["status"] == "PENDING"
    await psp(mode="normal")
    await asyncio.gather(*(api.resolve_now(order) for _ in range(3)))
    assert (await api.find(order)).json()["failure_code"] == "psp_timeout"
    assert len(await api.events(order)) == 1


async def test_reembolso_idempotente(make, psp):
    api, order = await make(), uid()
    payment = (await api.charge(order)).json()["id"]
    got = await asyncio.gather(*(api.refund(payment) for _ in range(5)))
    assert {(r.status_code, r.json()["status"]) for r in got} == {(200, "REFUNDED")}
    assert (await api.charge(order)).json()["status"] == "REFUNDED"
    assert (await api.refund(uid())).status_code == 404
    await psp(approval_rate=0)
    failed = (await api.charge(uid())).json()["id"]
    assert (await api.refund(failed)).json()["code"] == "invalid_transition"


# --- psp-sim ---------------------------------------------------------------------

def charge(reference):
    return {"reference": reference, "amount": {"amount_minor": 1, "currency": "MXN"}, "token": "t"}


async def test_psp_aprueba_el_70_por_ciento(psp):
    await psp(approval_rate=0.7)
    sem = asyncio.Semaphore(50)

    async def one():
        async with sem:
            return (await psp.http.post("/psp/charges", json=charge(uid()))).json()["result"]

    got = Counter(await asyncio.gather(*(one() for _ in range(2000))))
    assert 0.66 < got["approved"] / 2000 < 0.74


async def test_psp_retardo_por_defecto_y_repeticion(psp):
    r = await psp(mode="slow")
    assert (r.json()["delay_min_ms"], r.json()["delay_max_ms"]) == (3000, 6000)
    r = await psp(mode="normal")
    assert (r.json()["delay_min_ms"], r.json()["delay_max_ms"]) == (100, 500)
    reference, start = uid(), time.monotonic()
    first = (await psp.http.post("/psp/charges", json=charge(reference))).json()
    assert 0.1 <= time.monotonic() - start < 0.8
    await psp(approval_rate=0)
    assert (await psp.http.post("/psp/charges", json=charge(reference))).json() == first
    assert (await psp.http.get(f"/psp/charges/{reference}")).json() == first


async def test_psp_fallos_invalidos(psp):
    for bad in ({"mode": "x"}, {"approval_rate": 2}, {"delay_min_ms": 5},
                {"delay_min_ms": 5, "delay_max_ms": 1}):
        assert (await psp(**bad)).status_code == 422


# --- ticket.cancelled refund consumer (K2, R12 & R15) ----------------------------

def ticket_cancelled(order_id: str, ticket_id: str | None = None, *,
                     amount: int = 1000, reason: str = "HOLDER_CANCELLED",
                     currency: str = "MXN") -> Envelope:
    env = Envelope(
        type="ticket.cancelled",
        producer="reservation-service",
        data={
            "ticket_id": ticket_id or uid(),
            "event_id": uid(),
            "order_id": order_id,
            "holder_id": uid(),
            "payer_id": uid(),
            "seat_id": "Z1-R01-S01",
            "reason": reason,
            "refund_amount_minor": amount,
            "currency": currency,
            "cancelled_at": "2026-12-28T20:00:00Z",
        },
    )
    return env


async def test_ticket_cancelled_partial_and_full_refunds(make, psp):
    api, order = await make(), uid()
    payment = (await api.charge(order, amount=3000)).json()
    assert payment["status"] == "SUCCEEDED"

    processor = SqlProcessor(QUEUE, api.sessions)
    t1, t2, t3 = uid(), uid(), uid()

    # 1. First partial refund (R12): payment stays SUCCEEDED.
    msg1 = ticket_cancelled(order, t1, amount=1000, reason="HOLDER_CANCELLED")
    VALIDATORS["ticket.cancelled"].validate(json.loads(msg1.model_dump_json()))
    assert await processor.process(msg1, api.service.on_ticket_cancelled) is True
    assert await processor.process(msg1, api.service.on_ticket_cancelled) is False  # same event_id
    # Different event_id for the same ticket_id is also idempotent.
    msg1_dup = ticket_cancelled(order, t1, amount=1000, reason="HOLDER_CANCELLED")
    assert await processor.process(msg1_dup, api.service.on_ticket_cancelled) is True

    refunds = await api.rows(
        "SELECT ticket_id, amount_minor, reason FROM refunds WHERE payment_id = :p",
        p=payment["id"])
    assert len(refunds) == 1
    assert (str(refunds[0].ticket_id), refunds[0].amount_minor, refunds[0].reason) == (
        t1, 1000, "HOLDER_CANCELLED")
    assert (await api.find(order)).json()["status"] == "SUCCEEDED"

    # 2. Remaining two tickets refunded concurrently (R15): payment transitions to REFUNDED.
    msg2 = ticket_cancelled(order, t2, amount=1000, reason="EVENT_CANCELLED")
    msg3 = ticket_cancelled(order, t3, amount=1000, reason="EVENT_CANCELLED")
    for m in (msg2, msg3):
        VALIDATORS["ticket.cancelled"].validate(json.loads(m.model_dump_json()))

    results = await asyncio.gather(
        processor.process(msg2, api.service.on_ticket_cancelled),
        processor.process(msg3, api.service.on_ticket_cancelled),
    )
    assert results == [True, True]
    refunds = await api.rows(
        "SELECT amount_minor FROM refunds WHERE payment_id = :p", p=payment["id"])
    assert len(refunds) == 3
    assert sum(r.amount_minor for r in refunds) == 3000
    assert (await api.find(order)).json()["status"] == "REFUNDED"


async def test_ticket_cancelled_concurrent_same_ticket_id(make, psp):
    api, order, ticket = await make(), uid(), uid()
    payment = (await api.charge(order, amount=2000)).json()
    processor = SqlProcessor(QUEUE, api.sessions)

    envelopes = [ticket_cancelled(order, ticket, amount=1000) for _ in range(5)]
    await asyncio.gather(*(processor.process(e, api.service.on_ticket_cancelled) for e in envelopes))

    refunds = await api.rows("SELECT amount_minor FROM refunds WHERE payment_id = :p", p=payment["id"])
    assert [r.amount_minor for r in refunds] == [1000]
    assert (await api.find(order)).json()["status"] == "SUCCEEDED"


async def test_ticket_cancelled_invalid_and_unrefundable_cases(make, psp):
    api = await make()
    processor = SqlProcessor(QUEUE, api.sessions)

    # Unknown order -> PermanentError (DLQ)
    with pytest.raises(PermanentError):
        await processor.process(ticket_cancelled(uid()), api.service.on_ticket_cancelled)

    # Malformed payloads -> PermanentError (DLQ)
    for bad_data in (
        {"order_id": uid()},  # missing ticket_id
        {"ticket_id": "bad", "order_id": uid(), "refund_amount_minor": 100,
         "reason": "HOLDER_CANCELLED", "currency": "MXN"},
        {"ticket_id": uid(), "order_id": uid(), "refund_amount_minor": -1,
         "reason": "HOLDER_CANCELLED", "currency": "MXN"},
        {"ticket_id": uid(), "order_id": uid(), "refund_amount_minor": 100,
         "reason": "UNKNOWN", "currency": "MXN"},
        {"ticket_id": uid(), "order_id": uid(), "refund_amount_minor": 100,
         "reason": "HOLDER_CANCELLED", "currency": "USD"},
    ):
        env = Envelope(type="ticket.cancelled", producer="reservation-service", data=bad_data)
        with pytest.raises(PermanentError):
            await processor.process(env, api.service.on_ticket_cancelled)

    # FAILED payment -> PermanentError
    await psp(approval_rate=0)
    failed_order = uid()
    assert (await api.charge(failed_order, amount=1000)).json()["status"] == "FAILED"
    with pytest.raises(PermanentError):
        await processor.process(ticket_cancelled(failed_order, amount=1000),
                                api.service.on_ticket_cancelled)

    # Refund exceeding payment amount -> PermanentError and no refund row inserted
    await psp(approval_rate=1)
    ok_order = uid()
    ok_payment = (await api.charge(ok_order, amount=1000)).json()
    with pytest.raises(PermanentError):
        await processor.process(ticket_cancelled(ok_order, amount=1500),
                                api.service.on_ticket_cancelled)
    assert await api.rows("SELECT id FROM refunds WHERE payment_id = :p", p=ok_payment["id"]) == []

    # PENDING payment -> transient error (triggers retry, not DLQ)
    pending_order = uid()
    await api.rows(
        "INSERT INTO payments (id, order_id, request_hash, amount_minor, correlation_id, next_check_at) "
        "VALUES (gen_random_uuid(), :o, 'h', 1000, 'c', clock_timestamp())", o=pending_order)
    with pytest.raises(RuntimeError):
        await processor.process(ticket_cancelled(pending_order, amount=1000),
                                api.service.on_ticket_cancelled)

    # Payment already fully refunded via HTTP endpoint (S2) -> clean idempotent no-op
    http_refunded_order = uid()
    http_payment = (await api.charge(http_refunded_order, amount=1000)).json()
    assert (await api.refund(http_payment["id"])).status_code == 200
    assert await processor.process(ticket_cancelled(http_refunded_order, amount=1000),
                                   api.service.on_ticket_cancelled) is True
    assert await api.rows("SELECT id FROM refunds WHERE payment_id = :p",
                          p=http_payment["id"]) == []
