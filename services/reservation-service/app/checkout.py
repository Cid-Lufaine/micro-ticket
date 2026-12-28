"""Checkout (UC11) y consulta de la orden (UC12). Ninguna transacción queda abierta durante el cobro."""
import logging
import uuid
from datetime import datetime, timedelta
from typing import NamedTuple

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.errors import ProblemError, not_found

from . import closing, idempotency, metrics
from .breaker import Breaker, BreakerOpen, Permit
from .holds import event_mismatch, iso
from .payments import Payment, PaymentClient
from .settings import Settings
from .settlement import settle

log = logging.getLogger("ticketguard.checkout")
POLL_SEC = 5  # S2: el cliente consulta la orden cada 5 s


class Answer(NamedTuple):
    status: int
    body: dict  # si status ≥ 400: code, title, detail y extra
    replayed: bool = False

    def problem(self) -> ProblemError:
        return ProblemError(self.status, self.body["code"], self.body["title"],
                            self.body["detail"], **self.body["extra"])


class _Answered(Exception):
    """Hay respuesta sin cobrar: deshace la transacción (la clave nueva no se guarda)."""

    def __init__(self, answer: Answer):
        self.answer = answer


def _failed(error: ProblemError) -> Answer:
    return Answer(error.status, {"code": error.code, "title": error.title,
                                 "detail": error.detail, "extra": error.extra})


def _expired() -> ProblemError:
    return ProblemError(409, "hold_expired", "Hold expired", "The hold is no longer valid.")


class CheckoutService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], client: PaymentClient,
                 breaker: Breaker, settings: Settings):
        self.sessions, self.client, self.breaker, self.s = sessions, client, breaker, settings

    async def checkout(self, buyer: str, key: uuid.UUID, hold_id: uuid.UUID, header_event: str,
                       method: dict) -> Answer:
        permit: Permit | None = None
        try:
            async with self.sessions.begin() as session:
                total = await self._check(session, buyer, key, hold_id, header_event, method)
                permit = self._permit()
                order_id, deadline = await self._open(session, hold_id, total)
        except _Answered as stop:
            return stop.answer
        except BaseException:
            if permit is not None:
                permit.release()
            raise
        payment = None
        try:
            payment = await self.client.charge(order_id, total, method)
        finally:
            # Una llamada, un veredicto: sin resultado definitivo o con la pasarela caída es fallo;
            # un rechazo es una respuesta normal.
            if payment is not None and payment.decided and not payment.platform_failure:
                permit.success()
            else:
                permit.failure()
        try:
            return await self._finish(buyer, key, order_id, payment)
        except SQLAlchemyError as exc:
            # El cobro pudo salir bien: lo resolverá payment.completed o el reconciliador.
            log.warning("Resultado sin registrar: %s", type(exc).__name__,
                        extra={"order_id": str(order_id)})
            return self._pending(order_id, deadline)

    async def _check(self, session, buyer, key, hold_id, header_event, method) -> int:
        digest = idempotency.request_hash(f"POST /v1/holds/{hold_id}/checkout",
                                          {"payment_method": method})
        stored = await idempotency.claim(session, buyer, key, digest)
        if stored is not None and stored.status is not None:
            raise _Answered(Answer(stored.status, stored.response, True))
        args = {"id": hold_id, "u": buyer}
        hold = (await session.execute(text(
            "SELECT event_id, pass_id, total_minor FROM reservations "
            "WHERE id = :id AND buyer_id = :u"), args)).first()
        if hold is None:
            raise not_found()
        if str(hold.event_id) != header_event:
            raise event_mismatch()
        if stored is not None:  # la petición original no ha respondido: estado actual
            raise _Answered((await self._answer(session, hold_id=hold_id))._replace(replayed=True))
        await session.execute(text(
            "SELECT 1 FROM admissions WHERE pass_id = :p FOR NO KEY UPDATE"), {"p": hold.pass_id})
        # Consulta aparte: tras esperar el bloqueo hace falta una vista nueva.
        now = (await session.execute(text(
            "SELECT r.status, r.expires_at > clock_timestamp() AS valid, e.sale_status, "
            "EXISTS (SELECT 1 FROM orders WHERE reservation_id = r.id) AS ordered "
            "FROM reservations r JOIN events e USING (event_id) WHERE r.id = :id"), args)).one()
        if now.ordered:  # otra clave: una retención se cobra una vez
            raise _Answered(await self._answer(session, hold_id=hold_id))
        # PAUSED no afecta a una retención ya creada (R14).
        if now.status != "ACTIVE" or not now.valid or now.sale_status == "CANCELLED":
            raise _expired()
        return hold.total_minor

    def _permit(self) -> Permit:
        """Antes de pasar a PAYING: con el breaker abierto la retención no cambia."""
        try:
            return self.breaker.acquire()
        except BreakerOpen as exc:
            raise ProblemError(503, "payment_unavailable", "Payment unavailable",
                               "Payments are temporarily unavailable; the hold is kept.",
                               retry_after=exc.retry_after) from exc

    async def _open(self, session, hold_id, total) -> tuple[uuid.UUID, datetime]:
        # La fecha límite pasa a ser la del pago: como mucho 120 s más que la original (R9).
        row = (await session.execute(text(
            "UPDATE reservations SET status = 'PAYING', expires_at = clock_timestamp() + :extra "
            "WHERE id = :id AND status = 'ACTIVE' RETURNING event_id, buyer_id, expires_at"),
            {"id": hold_id, "extra": timedelta(
                seconds=self.s.hold_paying_extension_sec - self.s.paying_margin_sec)})).first()
        if row is None:
            raise closing.InvariantError("la retención cambió con el pase bloqueado")
        order_id = uuid.uuid4()
        await session.execute(text(
            "INSERT INTO orders (id, reservation_id, event_id, buyer_id, status, total_minor, "
            "next_check_at) VALUES (:o, :id, :e, :u, 'PENDING_PAYMENT', :total, "
            "clock_timestamp() + :wait)"),
            {"o": order_id, "id": hold_id, "e": row.event_id, "u": row.buyer_id, "total": total,
             "wait": timedelta(seconds=self.s.reconcile_interval_sec)})
        return order_id, row.expires_at

    async def _finish(self, buyer, key, order_id, payment: Payment | None) -> Answer:
        """Resultado y respuesta idempotente en la misma transacción."""
        messages, uncertain = [], None
        async with self.sessions.begin() as session:
            if payment is not None and payment.decided:
                messages = await settle(session, order_id, payment,
                                        max_attempts=self.s.max_failed_attempts)
            else:
                uncertain = (await session.execute(text(
                    "UPDATE orders SET status = 'PAYMENT_UNCERTAIN', "
                    "uncertain_at = clock_timestamp(), next_check_at = clock_timestamp() + :wait "
                    "WHERE id = :o AND status = 'PENDING_PAYMENT' RETURNING 1"),
                    {"o": order_id,
                     "wait": timedelta(seconds=self.s.reconcile_interval_sec)})).first()
            answer = await self._answer(session, order_id=order_id)
            await idempotency.store(session, buyer, key, answer.status, answer.body)
        closing.count(messages)
        if uncertain:
            metrics.UNCERTAIN.inc()
        return answer

    @staticmethod
    def _pending(order_id, deadline) -> Answer:
        return Answer(202, {"order_id": str(order_id), "status": "PAYMENT_UNCERTAIN",
                            "hold_expires_at": iso(deadline), "retry_after": POLL_SEC})

    async def _answer(self, session, *, order_id=None, hold_id=None) -> Answer:
        """Respuesta según el estado guardado: 200 solo si la orden ya es PAID."""
        where = "o.id = :v" if order_id else "o.reservation_id = :v"
        o = (await session.execute(text(
            "SELECT o.id, o.status, r.expires_at, r.close_reason, coalesce(a.count, 0) AS attempts "
            "FROM orders o JOIN reservations r ON r.id = o.reservation_id LEFT JOIN attempts a "
            "ON (a.event_id, a.user_id, a.pass_id) = (r.event_id, r.buyer_id, r.pass_id) "
            f"WHERE {where}"), {"v": order_id or hold_id})).one()
        if o.status == "PAID":
            return Answer(200, {"order_id": str(o.id), "status": "PAID"})
        if o.status in ("PENDING_PAYMENT", "PAYMENT_UNCERTAIN"):
            return self._pending(o.id, o.expires_at)
        if o.status == "EXPIRED_UNPAID":
            return _failed(_expired())
        left = max(0, self.s.max_failed_attempts - o.attempts)
        if o.close_reason == "PLATFORM_FAILURE":
            return _failed(ProblemError(
                402, "payment_declined", "Payment failed",
                "The payment could not be processed; the seats were released and the attempt "
                "does not count.", attempts_left=left, reason="platform_failure"))
        return _failed(ProblemError(
            402, "payment_declined", "Payment declined",
            "The payment was declined; the seats were released.", attempts_left=left))

    # --- Orden -------------------------------------------------------------------

    async def order(self, buyer: str, order_id: uuid.UUID, header_event: str) -> dict:
        async with self.sessions() as session:
            # Una sola consulta: estado y tickets son de la misma vista.
            o = (await session.execute(text(
                "SELECT o.*, (SELECT array_agg(t.id ORDER BY t.seat_id) FROM tickets t "
                "WHERE t.order_id = o.id) AS ticket_ids "
                "FROM orders o WHERE o.id = :o AND o.buyer_id = :u"),
                {"o": order_id, "u": buyer})).first()
        if o is None:
            raise not_found()
        if str(o.event_id) != header_event:
            raise event_mismatch()
        body = {"id": str(o.id), "hold_id": str(o.reservation_id), "event_id": str(o.event_id),
                "status": o.status, "total": {"amount_minor": o.total_minor, "currency": "MXN"}}
        if o.status == "PAID":
            body["ticket_ids"] = [str(t) for t in o.ticket_ids]
        elif o.resolved_at is None:
            body["retry_after"] = POLL_SEC
        return body
