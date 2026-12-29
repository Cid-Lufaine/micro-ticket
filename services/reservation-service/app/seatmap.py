"""Seat map (IMP-46): which seats of an event are not free, to draw them in the client.

It only informs: the assignment is still the hold's UPDATE ... WHERE status='FREE'. Each instance
keeps the answer of each event for a moment so that the polling of many clients does not reach the database.
"""
import time
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.errors import not_found

from .holds import iso


class SeatMapService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], ttl_sec: float = 1.0):
        self.sessions, self.ttl = sessions, ttl_sec
        self._cache: dict[uuid.UUID, tuple[float, dict]] = {}

    async def unavailable(self, event_id: uuid.UUID) -> dict:
        hit = self._cache.get(event_id)
        if hit and time.monotonic() - hit[0] < self.ttl:
            return hit[1]
        async with self.sessions() as session:
            known = (await session.execute(text("SELECT statement_timestamp() FROM events WHERE event_id = :e"),
                                           {"e": event_id})).scalar()
            if known is None:
                raise not_found()
            seats = (await session.execute(text(
                "SELECT seat_id FROM seats WHERE event_id = :e AND status <> 'FREE' ORDER BY seat_id"),
                {"e": event_id})).scalars().all()
        body = {"event_id": str(event_id), "unavailable": list(seats), "as_of": iso(known)}
        if len(self._cache) > 1000:  # few events per stack; bounds the memory if random ids arrive
            self._cache.clear()
        self._cache[event_id] = (time.monotonic(), body)
        return body
