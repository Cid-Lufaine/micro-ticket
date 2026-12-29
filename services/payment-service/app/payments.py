"""Idempotent charge by order_id, resolution of PENDING charges and refund."""
import asyncio
import hashlib
import json
import logging
import uuid
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.context import correlation_id, current_correlation_id
from ticketguard_common.errors import ProblemError, not_found
from ticketguard_common.messaging.consumer import PermanentError
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

from . import metrics
from .psp import Psp, Result
from .settings import Settings

log = logging.getLogger("ticketguard.payments")
COLUMNS = "id, order_id, status, amount_minor, failure_code"
FINAL = {Result.APPROVED: ("SUCCEEDED", None), Result.DECLINED: ("FAILED", "declined"),
         Result.NOT_CHARGED: ("FAILED", "psp_timeout")}


def present(row) -> dict:
    return {"id": str(row.id), "order_id": str(row.order_id), "status": row.status,
            "amount": {"amount_minor": row.amount_minor, "currency": "MXN"},
            "failure_code": row.failure_code}


class PaymentService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], psp: Psp, settings: Settings):
        self.sessions, self.psp, self.s = sessions, psp, settings

    async def create(self, order_id: uuid.UUID, amount: int, method: dict) -> tuple[dict, bool]:
        """(payment, repeated). The charge is recorded PENDING before the payment provider is called."""
        # Only the hash of the body: the data of the payment method is not stored (R11).
        digest = hashlib.sha256(json.dumps(
            [str(order_id), amount, method], sort_keys=True).encode()).hexdigest()
        wait = timedelta(seconds=self.s.psp_timeout_sec + self.s.psp_resolve_interval_sec)
        async with self.sessions.begin() as session:
            new = (await session.execute(text(
                "INSERT INTO payments (id, order_id, request_hash, amount_minor, correlation_id, "
                "next_check_at) VALUES (:id, :o, :h, :a, :c, clock_timestamp() + :wait) "
                f"ON CONFLICT (order_id) DO NOTHING RETURNING {COLUMNS}"),
                {"id": uuid.uuid4(), "o": order_id, "h": digest, "a": amount,
                 "c": current_correlation_id(), "wait": wait})).first()
            if new is None:
                old = (await session.execute(text(
                    f"SELECT request_hash, {COLUMNS} FROM payments WHERE order_id = :o"),
                    {"o": order_id})).one()
                if old.request_hash != digest:
                    raise ProblemError(422, "idempotency_key_reuse", "Idempotency key reused",
                                       "The order was already charged with a different body.")
                return present(old), True
        result = await self.psp.charge(new.id, amount, method["token"])
        return await self._complete(new.id, result), False

    async def _complete(self, payment_id: uuid.UUID, result: Result) -> dict:
        """PENDING → final only once, with payment.completed in the same transaction."""
        final, changed = FINAL.get(result), None
        async with self.sessions.begin() as session:
            if final is not None:
                changed = (await session.execute(text(
                    "UPDATE payments SET status = :s, failure_code = :f, "
                    "completed_at = clock_timestamp() WHERE id = :id AND status = 'PENDING' "
                    f"RETURNING correlation_id, {COLUMNS}"),
                    {"s": final[0], "f": final[1], "id": payment_id})).first()
            if changed is not None:
                await add_to_outbox(session, Envelope(
                    type="payment.completed", producer="payment-service",
                    correlation_id=changed.correlation_id, data={
                        "payment_id": str(changed.id), "order_id": str(changed.order_id),
                        "status": changed.status, "failure_code": changed.failure_code}))
            row = changed or (await session.execute(text(
                f"SELECT {COLUMNS} FROM payments WHERE id = :id"), {"id": payment_id})).one()
        if changed is not None:
            metrics.PAYMENTS.labels(changed.status, changed.failure_code or "").inc()
            log.info("Charge %s", changed.status, extra={"order_id": str(changed.order_id)})
        return present(row)

    async def find(self, *, payment_id: uuid.UUID | None = None,
                   order_id: uuid.UUID | None = None) -> dict:
        where, value = ("id = :v", payment_id) if payment_id else ("order_id = :v", order_id)
        async with self.sessions() as session:
            row = (await session.execute(text(
                f"SELECT {COLUMNS} FROM payments WHERE {where}"), {"v": value})).first()
        if row is None:
            raise not_found()
        return present(row)

    async def refund(self, payment_id: uuid.UUID) -> dict:
        async with self.sessions.begin() as session:
            row = (await session.execute(text(
                "UPDATE payments SET status = 'REFUNDED', refunded_at = clock_timestamp() "
                f"WHERE id = :id AND status = 'SUCCEEDED' RETURNING {COLUMNS}"),
                {"id": payment_id})).first()
        if row is not None:
            metrics.REFUNDS.inc()
            log.info("Refund", extra={"order_id": str(row.order_id)})
            return present(row)
        found = await self.find(payment_id=payment_id)
        if found["status"] != "REFUNDED":
            raise ProblemError(409, "invalid_transition", "Invalid transition",
                               "The payment is not SUCCEEDED.")
        return found

    async def on_ticket_cancelled(self, session: AsyncSession, envelope: Envelope) -> None:
        """Consumes ticket.cancelled (R12, R15) and records an idempotent refund per ticket_id."""
        data = envelope.data
        try:
            ticket_id = uuid.UUID(str(data["ticket_id"]))
            order_id = uuid.UUID(str(data["order_id"]))
            amount_minor = data["refund_amount_minor"]
            reason = data["reason"]
            currency = data["currency"]
        except (KeyError, ValueError, TypeError) as exc:
            raise PermanentError("invalid ticket.cancelled payload") from exc

        if (
            isinstance(amount_minor, bool)
            or not isinstance(amount_minor, int)
            or amount_minor < 0
            or reason not in ("HOLDER_CANCELLED", "EVENT_CANCELLED")
            or currency != "MXN"
        ):
            raise PermanentError("invalid ticket.cancelled fields")

        payment = (await session.execute(text(
            "SELECT id, order_id, status, amount_minor FROM payments "
            "WHERE order_id = :o FOR UPDATE"), {"o": order_id})).first()
        if payment is None or payment.status == "FAILED":
            raise PermanentError(f"payment not refundable for order {order_id}")
        if payment.status == "PENDING":
            raise RuntimeError(f"payment still pending for order {order_id}")

        existing = (await session.execute(text(
            "SELECT id FROM refunds WHERE ticket_id = :t"), {"t": ticket_id})).first()
        if existing is not None:
            return

        already_refunded = int((await session.execute(text(
            "SELECT COALESCE(SUM(amount_minor), 0) FROM refunds WHERE payment_id = :p"),
            {"p": payment.id})).scalar_one())

        # If the whole payment was already refunded via the HTTP full-refund endpoint (S2),
        # there are no per-ticket refund rows and no further refund should be applied.
        if payment.status == "REFUNDED" and already_refunded == 0:
            log.info("Payment already fully refunded",
                     extra={"order_id": str(order_id), "ticket_id": str(ticket_id)})
            return

        if already_refunded + amount_minor > payment.amount_minor:
            raise PermanentError("refund amount exceeds payment total")

        inserted = (await session.execute(text(
            "INSERT INTO refunds (id, payment_id, ticket_id, amount_minor, reason) "
            "VALUES (:id, :p, :t, :a, :r) ON CONFLICT (ticket_id) DO NOTHING RETURNING id"),
            {"id": uuid.uuid4(), "p": payment.id, "t": ticket_id,
             "a": amount_minor, "r": reason})).first()
        if inserted is None:
            return

        if already_refunded + amount_minor == payment.amount_minor and payment.status == "SUCCEEDED":
            await session.execute(text(
                "UPDATE payments SET status = 'REFUNDED', refunded_at = clock_timestamp() "
                "WHERE id = :p AND status = 'SUCCEEDED'"), {"p": payment.id})

        metrics.REFUNDS.inc()
        log.info("Ticket refunded", extra={
            "order_id": str(order_id), "ticket_id": str(ticket_id),
            "amount_minor": amount_minor, "reason": reason})

    # --- PENDING charges (background task) -------------------------------------

    async def run_resolver(self) -> None:
        while True:
            await self.resolve()
            await asyncio.sleep(self.s.psp_resolve_interval_sec / 2)

    async def resolve(self) -> int:
        """Asks the provider about the charges without a result (also after a crash of our own)."""
        async with self.sessions.begin() as session:
            due = (await session.execute(text(
                "UPDATE payments SET next_check_at = clock_timestamp() + :wait WHERE id IN ("
                "SELECT id FROM payments WHERE status = 'PENDING' "
                "AND next_check_at <= clock_timestamp() ORDER BY next_check_at LIMIT 20 "
                "FOR NO KEY UPDATE SKIP LOCKED) RETURNING id, correlation_id, "
                "created_at < clock_timestamp() - CAST(:settled AS interval) AS settled"),
                {"wait": timedelta(seconds=self.s.psp_resolve_interval_sec),
                 "settled": timedelta(seconds=self.s.psp_not_found_after_sec)})).all()
        results = await asyncio.gather(*(self.psp.find(r.id) for r in due))
        for r, result in zip(due, results, strict=True):
            # A recent 404 could be a charge still on its way to the provider.
            if result is Result.UNKNOWN or (result is Result.NOT_CHARGED and not r.settled):
                continue
            token = correlation_id.set(r.correlation_id)
            try:
                await self._complete(r.id, result)
            finally:
                correlation_id.reset(token)
        return len(due)
