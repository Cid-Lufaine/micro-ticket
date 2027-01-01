"""My tickets (UC13): as holder or as payer. Cancelling a ticket (UC14, R12)."""
import base64
import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.errors import ProblemError, not_found
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

from .closing import PRODUCER, InvariantError
from .holds import event_mismatch, iso

log = logging.getLogger("ticketguard.tickets")

COLUMN = {"holder": "holder_id", "buyer": "payer_id"}


def present(t) -> dict:
    return {"id": str(t.id), "event_id": str(t.event_id), "order_id": str(t.order_id),
            "seat_id": t.seat_id, "holder_id": str(t.holder_id), "payer_id": str(t.payer_id),
            "status": t.status, "issued_at": iso(t.issued_at)} | ({
                "cancelled_at": iso(t.cancelled_at), "cancellation_reason": t.cancellation_reason,
                "refund": {"amount_minor": t.refund_minor, "currency": "MXN"}}
                if t.status == "CANCELLED" else {})


async def cancel_tickets(session: AsyncSession, ids: Sequence[uuid.UUID], reason: str) -> int:
    """Cancels the ISSUED tickets among `ids`: seat back to FREE, the holder's claim released (they may get a
    seat again), availability recomputed and one ticket.cancelled each, refunding the price paid for the seat (it may have changed since, R14).

    The reservation stays CONFIRMED and its order PAID: they record the sale that happened. The caller locked
    the tickets; returns how many changed (0 when already cancelled).
    """
    cancelled = (await session.execute(text(
        "UPDATE tickets t SET status = 'CANCELLED', cancelled_at = clock_timestamp(), "
        "cancellation_reason = :reason, refund_minor = coalesce(rs.price_minor, s.price_minor) "
        "FROM seats s, orders o, reservation_seats rs "
        "WHERE t.id = ANY(:ids) AND t.status = 'ISSUED' "
        "AND (s.event_id, s.seat_id) = (t.event_id, t.seat_id) AND o.id = t.order_id "
        "AND (rs.reservation_id, rs.seat_id) = (o.reservation_id, t.seat_id) "
        "RETURNING t.id, t.event_id, t.order_id, t.holder_id, t.payer_id, t.seat_id, "
        "t.refund_minor, t.cancelled_at"), {"ids": list(ids), "reason": reason})).all()
    if not cancelled:
        return 0
    freed = (await session.execute(text(
        "UPDATE seats s SET status = 'FREE' FROM unnest(CAST(:events AS uuid[]), CAST(:seats AS text[])) "
        "AS c(event_id, seat_id) WHERE (s.event_id, s.seat_id) = (c.event_id, c.seat_id) "
        "AND s.status = 'SOLD' RETURNING s.event_id, s.zone_id"),
        {"events": [t.event_id for t in cancelled], "seats": [t.seat_id for t in cancelled]})).all()
    if len(freed) != len(cancelled):
        raise InvariantError(f"{len(freed)} seats freed for {len(cancelled)} tickets")
    await session.execute(text(
        "DELETE FROM claims c USING orders o, unnest(CAST(:orders AS uuid[]), CAST(:holders AS uuid[])) "
        "AS t(order_id, holder_id) WHERE o.id = t.order_id AND c.reservation_id = o.reservation_id "
        "AND c.user_id = t.holder_id"),
        {"orders": [t.order_id for t in cancelled], "holders": [t.holder_id for t in cancelled]})
    # If every ticket in an order is now cancelled, release the buyer's I3 lock so they can re-queue and buy again.
    await session.execute(text(
        "UPDATE reservations r SET active_buyer = false FROM orders o "
        "WHERE o.id = ANY(CAST(:orders AS uuid[])) AND r.id = o.reservation_id "
        "AND r.status = 'CONFIRMED' AND r.active_buyer "
        "AND NOT EXISTS (SELECT 1 FROM tickets t WHERE t.order_id = o.id AND t.status = 'ISSUED')"),
        {"orders": list({t.order_id for t in cancelled})})
    await session.execute(text("INSERT INTO availability_changes (event_id, zone_id) VALUES (:e, :z)"),
                          [{"e": e, "z": z} for e, z in {tuple(r) for r in freed}])
    for t in cancelled:
        await add_to_outbox(session, Envelope(type="ticket.cancelled", producer=PRODUCER, data={
            "ticket_id": str(t.id), "event_id": str(t.event_id), "order_id": str(t.order_id),
            "holder_id": str(t.holder_id), "payer_id": str(t.payer_id), "seat_id": t.seat_id,
            "reason": reason, "refund_amount_minor": t.refund_minor, "currency": "MXN",
            "cancelled_at": iso(t.cancelled_at)}))
    return len(cancelled)


class TicketService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self.sessions = sessions

    async def get(self, user: str, ticket_id: uuid.UUID, header_event: str) -> dict:
        async with self.sessions() as session:
            ticket = (await session.execute(text(
                "SELECT * FROM tickets WHERE id = :t AND :u IN (holder_id, payer_id)"),
                {"t": ticket_id, "u": uuid.UUID(user)})).first()
        if ticket is None:
            raise not_found()
        if str(ticket.event_id) != header_event:
            raise event_mismatch()
        return present(ticket)

    async def cancel(self, user: str, ticket_id: uuid.UUID, header_event: str) -> dict:
        """R12: only the holder, up to the event's cancellation window. Repeating it answers the same ticket."""
        async with self.sessions() as session, session.begin():
            ticket = (await session.execute(text(
                "SELECT t.*, e.starts_at, e.cancellation_window_hours FROM tickets t "
                "JOIN events e USING (event_id) WHERE t.id = :t AND :u IN (t.holder_id, t.payer_id) "
                "FOR UPDATE OF t"), {"t": ticket_id, "u": uuid.UUID(user)})).first()
            if ticket is None:
                raise not_found()
            if str(ticket.event_id) != header_event:
                raise event_mismatch()
            if str(ticket.holder_id) != user:
                raise ProblemError(403, "not_ticket_holder", "Not the holder",
                                   "Only the ticket's holder can cancel it.")
            if ticket.status == "ISSUED":
                deadline = ticket.starts_at - timedelta(hours=ticket.cancellation_window_hours) \
                    if ticket.starts_at is not None else None  # starts_at comes with event.published
                if deadline is not None and datetime.now(UTC) >= deadline:
                    raise ProblemError(409, "cancellation_window_closed", "Too late to cancel",
                                       f"Tickets can be cancelled until {iso(deadline)}.")
                await cancel_tickets(session, [ticket_id], "HOLDER_CANCELLED")
                log.info("Ticket cancelled by its holder", extra={"ticket_id": str(ticket_id)})
            row = (await session.execute(text("SELECT * FROM tickets WHERE id = :t"), {"t": ticket_id})).first()
            return present(row)

    async def list(self, user: str, role: str, limit: int, cursor: str | None) -> dict:
        column, args = COLUMN[role], {"u": user, "limit": limit + 1}
        where = f"{column} = :u"
        if cursor is not None:
            try:
                args["c"] = uuid.UUID(bytes=base64.urlsafe_b64decode(cursor))
            except ValueError as exc:
                raise ProblemError(422, "validation_error", "Invalid request",
                                   "Invalid cursor.") from exc
            where += (" AND (issued_at, id) < (SELECT issued_at, id FROM tickets "
                      f"WHERE id = :c AND {column} = :u)")
        async with self.sessions() as session:
            rows = (await session.execute(text(
                f"SELECT * FROM tickets WHERE {where} "
                "ORDER BY issued_at DESC, id DESC LIMIT :limit"), args)).all()
        more, rows = len(rows) > limit, rows[:limit]
        last = base64.urlsafe_b64encode(rows[-1].id.bytes).decode() if more else None
        return {"items": [present(t) for t in rows], "next_cursor": last}
