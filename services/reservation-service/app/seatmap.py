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
        self._cache: dict[tuple[uuid.UUID, str | None], tuple[float, dict]] = {}

    async def unavailable(self, event_id: uuid.UUID, zone_id: str | None = None) -> dict:
        """With zone_id, only the seats of that zone: the client asks for the one it is showing."""
        key = (event_id, zone_id)
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < self.ttl:
            return hit[1]
        async with self.sessions() as session:
            known = (await session.execute(text(
                "SELECT statement_timestamp() FROM events WHERE event_id = :e AND (CAST(:z AS text) IS NULL "
                "OR EXISTS (SELECT 1 FROM zones WHERE event_id = :e AND zone_id = :z))"),
                {"e": event_id, "z": zone_id})).scalar()
            if known is None:
                raise not_found()
            seats = (await session.execute(text(
                "SELECT seat_id FROM seats WHERE event_id = :e AND status <> 'FREE' "
                "AND (CAST(:z AS text) IS NULL OR zone_id = :z) ORDER BY seat_id"),
                {"e": event_id, "z": zone_id})).scalars().all()
        body = {"event_id": str(event_id), "unavailable": list(seats), "as_of": iso(known)}
        if len(self._cache) > 1000:  # few events per stack; bounds the memory if random ids arrive
            self._cache.clear()
        self._cache[key] = (time.monotonic(), body)
        return body
