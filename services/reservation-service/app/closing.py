"""End of a hold without a sale: a single path to cancel, expire and decline."""
import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

from . import metrics

PRODUCER = "reservation-service"
COUNTED = {"EXPIRED", "CANCELLED_BY_USER", "PAYMENT_DECLINED"}  # R10


class InvariantError(RuntimeError):
    """The database contradicts an invariant: the transaction is undone."""


async def release(session: AsyncSession, ids: Sequence[uuid.UUID], status: str, reason: str, *,
                  max_attempts: int, source: str = "ACTIVE",
                  order_status: str | None = None) -> list[dict]:
    """Frees the reservations still in `source` (I5) and returns their hold.closed.

    With source=PAYING it also closes their order, with `order_status`.
    The caller has already locked the admissions rows of those reservations and, after the commit, calls `count`.
    """
    closed = (await session.execute(text(
        "UPDATE reservations SET status = :status, close_reason = :reason, "
        "closed_at = clock_timestamp() "
        "WHERE id = ANY(:ids) AND status = :source RETURNING id, event_id, buyer_id, pass_id"),
        {"status": status, "reason": reason, "source": source, "ids": list(ids)})).all()
    if not closed:
        return []
    args = {"ids": [r.id for r in closed]}
    if source == "PAYING":
        orders = (await session.execute(text(
            "UPDATE orders SET status = :status, resolved_at = clock_timestamp() "
            "WHERE reservation_id = ANY(:ids) "
            "AND status IN ('PENDING_PAYMENT','PAYMENT_UNCERTAIN') RETURNING id"),
            args | {"status": order_status})).all()
        if len(orders) != len(closed):
            raise InvariantError(f"{len(orders)} pending orders for {len(closed)} reservations")
    counts = reason in COUNTED
    if counts:
        rows = await session.execute(text(
            "INSERT INTO attempts (event_id, user_id, pass_id, count) "
            "SELECT event_id, buyer_id, pass_id, 1 FROM reservations WHERE id = ANY(:ids) "
            "ON CONFLICT (event_id, user_id, pass_id) DO UPDATE SET count = attempts.count + 1 "
            "RETURNING pass_id, count"), args)
    else:
        rows = await session.execute(text(
            "SELECT a.pass_id, a.count FROM attempts a JOIN reservations r "
            "ON (a.event_id, a.user_id, a.pass_id) = (r.event_id, r.buyer_id, r.pass_id) "
            "WHERE r.id = ANY(:ids)"), args)
    attempts = {pass_id: n for pass_id, n in rows}

    await session.execute(text("DELETE FROM claims WHERE reservation_id = ANY(:ids)"), args)
    freed = (await session.execute(text(
        "UPDATE seats s SET status = 'FREE' FROM reservation_seats rs "
        "WHERE rs.reservation_id = ANY(:ids) AND s.event_id = rs.event_id "
        "AND s.seat_id = rs.seat_id AND s.status = 'HELD' RETURNING s.event_id, s.zone_id"),
        args)).all()
    expected = (await session.execute(text(
        "SELECT count(*) FROM reservation_seats WHERE reservation_id = ANY(:ids)"),
        args)).scalar_one()
    if len(freed) != expected:
        raise InvariantError(f"{len(freed)} seats freed out of {expected}")
    await session.execute(text(
        "INSERT INTO availability_changes (event_id, zone_id) VALUES (:e, :z)"),
        [{"e": e, "z": z} for e, z in {tuple(r) for r in freed}])

    messages = []
    for r in closed:
        data = {"hold_id": str(r.id), "event_id": str(r.event_id), "user_id": str(r.buyer_id),
                "pass_id": r.pass_id, "reason": reason, "counts_as_attempt": counts,
                "attempts": attempts.get(r.pass_id, 0)}
        await add_to_outbox(session, Envelope(type="hold.closed", producer=PRODUCER, data=data))
        messages.append(data | {"exhausted": counts and data["attempts"] == max_attempts})
    return messages


def count(messages: list[dict]) -> None:
    for m in messages:
        metrics.CLOSED.labels(m["event_id"], m["reason"]).inc()
        if m["exhausted"]:
            metrics.ATTEMPTS_EXHAUSTED.labels(m["event_id"]).inc()
