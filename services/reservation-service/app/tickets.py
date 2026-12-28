"""Mis tickets (UC13): como titular o como pagador."""
import base64
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.errors import ProblemError, not_found

from .holds import event_mismatch, iso

COLUMN = {"holder": "holder_id", "buyer": "payer_id"}


def present(t) -> dict:
    return {"id": str(t.id), "event_id": str(t.event_id), "order_id": str(t.order_id),
            "seat_id": t.seat_id, "holder_id": str(t.holder_id), "payer_id": str(t.payer_id),
            "status": t.status, "issued_at": iso(t.issued_at)}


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
