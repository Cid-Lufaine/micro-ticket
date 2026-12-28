"""Sales totals of an event for its owner (UC20). The owner comes from event.published: catalog is not asked."""
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.errors import not_found

from .holds import event_mismatch, iso

COUNTS = ("free", "held", "sold")


def _money(amount: int) -> dict:
    return {"amount_minor": amount, "currency": "MXN"}


class SalesService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self.sessions = sessions

    async def totals(self, owner: str, event_id: uuid.UUID, header_event: uuid.UUID) -> dict:
        async with self.sessions() as session:
            at = (await session.execute(text(
                "SELECT statement_timestamp() FROM events WHERE event_id = :e AND owner_id = :o"),
                {"e": event_id, "o": uuid.UUID(owner)})).scalar()
            if at is None:  # another manager's event looks like an unknown one
                raise not_found()
            if header_event != event_id:
                raise event_mismatch()
            # One statement: counts and revenue belong to the same snapshot. Revenue is what was paid for the
            # tickets still ISSUED, whatever the current price (R14).
            rows = (await session.execute(text(
                "SELECT s.zone_id, count(*) FILTER (WHERE s.status = 'FREE') AS free, "
                "count(*) FILTER (WHERE s.status = 'HELD') AS held, "
                "count(*) FILTER (WHERE s.status = 'SOLD') AS sold, "
                "coalesce(sum(coalesce(rs.price_minor, s.price_minor)) FILTER (WHERE t.id IS NOT NULL), 0)::bigint "
                "AS revenue FROM seats s "
                "LEFT JOIN tickets t ON (t.event_id, t.seat_id) = (s.event_id, s.seat_id) AND t.status = 'ISSUED' "
                "LEFT JOIN orders o ON o.id = t.order_id "
                "LEFT JOIN reservation_seats rs ON (rs.reservation_id, rs.seat_id) = (o.reservation_id, s.seat_id) "
                "WHERE s.event_id = :e GROUP BY s.zone_id ORDER BY s.zone_id"), {"e": event_id})).all()
        return {"event_id": str(event_id), "as_of": iso(at),
                "zones": [{"zone_id": r.zone_id, "free": r.free, "held": r.held, "sold": r.sold,
                           "revenue": _money(r.revenue)} for r in rows],
                "totals": {k: sum(getattr(r, k) for r in rows) for k in COUNTS}
                | {"revenue": _money(sum(r.revenue for r in rows))}}
