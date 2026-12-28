"""Desenlace de una orden: una sola ruta para la respuesta síncrona, payment.completed y el
reconciliador. La puerta es el UPDATE condicional de la reserva (I5): el primero decide y el resto no
tiene efecto (I4)."""
import logging
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

from . import closing
from .closing import PRODUCER, InvariantError
from .payments import Payment

log = logging.getLogger("ticketguard.settlement")


async def settle(session: AsyncSession, order_id: uuid.UUID, payment: Payment, *,
                 max_attempts: int) -> list[dict]:
    """Aplica un resultado definitivo. Tras el commit, quien llama pasa lo devuelto a closing.count."""
    if not payment.decided:
        raise ValueError(f"resultado no definitivo: {payment.status}")
    order = (await session.execute(text(
        "SELECT o.reservation_id, r.pass_id FROM orders o JOIN reservations r "
        "ON r.id = o.reservation_id WHERE o.id = :o"), {"o": order_id})).first()
    if order is None:  # de otro stack de evento
        log.warning("Pago de una orden desconocida", extra={"order_id": str(order_id)})
        return []
    # El pase antes que la reserva: mismo orden que la retención y el cierre.
    await session.execute(text("SELECT 1 FROM admissions WHERE pass_id = :p FOR NO KEY UPDATE"),
                          {"p": order.pass_id})
    if payment.status == "SUCCEEDED":
        messages = await _confirm(session, order_id, order.reservation_id, payment.id)
        if not messages:
            await _compensate(session, order_id, payment.id)
        return messages
    # R10: una falla de la plataforma no cuenta como intento (IMP-19).
    reason = "PLATFORM_FAILURE" if payment.platform_failure else "PAYMENT_DECLINED"
    return await closing.release(
        session, [order.reservation_id], "PAYMENT_DECLINED", reason, source="PAYING",
        order_status="PAYMENT_FAILED", max_attempts=max_attempts)


async def _confirm(session: AsyncSession, order_id, reservation_id, payment_id) -> list[dict]:
    r = (await session.execute(text(
        "UPDATE reservations SET status = 'CONFIRMED', close_reason = 'PAID', "
        "closed_at = clock_timestamp() WHERE id = :id AND status = 'PAYING' "
        "RETURNING event_id, buyer_id, pass_id, closed_at"), {"id": reservation_id})).first()
    if r is None:
        return []
    args = {"id": reservation_id, "o": order_id}
    paid = (await session.execute(text(
        "UPDATE orders SET status = 'PAID', resolved_at = clock_timestamp(), payment_id = :p "
        "WHERE id = :o AND status IN ('PENDING_PAYMENT','PAYMENT_UNCERTAIN') RETURNING 1"),
        args | {"p": payment_id})).all()
    sold = (await session.execute(text(
        "UPDATE seats s SET status = 'SOLD' FROM reservation_seats rs "
        "WHERE rs.reservation_id = :id AND s.event_id = rs.event_id "
        "AND s.seat_id = rs.seat_id AND s.status = 'HELD' RETURNING s.zone_id"), args)).scalars().all()
    tickets = (await session.execute(text(
        "INSERT INTO tickets (id, event_id, seat_id, order_id, holder_id, payer_id, issued_at) "
        "SELECT gen_random_uuid(), event_id, seat_id, :o, beneficiary_id, :buyer, :at "
        "FROM reservation_seats WHERE reservation_id = :id "
        "RETURNING id, seat_id, holder_id"),
        args | {"buyer": r.buyer_id, "at": r.closed_at})).all()
    if len(paid) != 1 or not tickets or len(sold) != len(tickets):
        raise InvariantError(f"{len(paid)} órdenes, {len(sold)} asientos, {len(tickets)} tickets")
    # Los claims se conservan: son de los tickets (I2).
    await session.execute(text(
        "INSERT INTO availability_changes (event_id, zone_id) VALUES (:e, :z)"),
        [{"e": r.event_id, "z": z} for z in set(sold)])
    for t in tickets:
        await add_to_outbox(session, Envelope(type="ticket.issued", producer=PRODUCER, data={
            "ticket_id": str(t.id), "event_id": str(r.event_id), "holder_id": str(t.holder_id),
            "payer_id": str(r.buyer_id), "seat_id": t.seat_id}))
    attempts = (await session.execute(text(
        "SELECT count FROM attempts WHERE (event_id, user_id, pass_id) = (:e, :u, :p)"),
        {"e": r.event_id, "u": r.buyer_id, "p": r.pass_id})).scalar()
    data = {"hold_id": str(reservation_id), "event_id": str(r.event_id),
            "user_id": str(r.buyer_id), "pass_id": r.pass_id, "reason": "PAID",
            "counts_as_attempt": False, "attempts": attempts or 0}
    await add_to_outbox(session, Envelope(type="hold.closed", producer=PRODUCER, data=data))
    return [data | {"exhausted": False}]


async def _compensate(session: AsyncSession, order_id, payment_id) -> None:
    """Pago exitoso sobre una orden ya cerrada sin venta: se anota su reembolso (S2 paso 7).

    Si la orden está PAID es el segundo aviso del mismo pago y no se hace nada.
    """
    asked = (await session.execute(text(
        "UPDATE orders SET refund_status = 'REQUESTED', payment_id = :p, "
        "refund_next_at = clock_timestamp() WHERE id = :o AND refund_status IS NULL "
        "AND status IN ('PAYMENT_FAILED','EXPIRED_UNPAID') RETURNING 1"),
        {"o": order_id, "p": payment_id})).first()
    if asked:
        log.warning("Pago tardío: se reembolsa", extra={"order_id": str(order_id)})
