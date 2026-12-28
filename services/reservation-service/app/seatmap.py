"""Mapa de asientos (IMP-46): qué asientos de un evento no están libres, para pintarlos en el cliente.

Es informativo: la asignación sigue siendo el UPDATE ... WHERE status='FREE' de la retención. Cada instancia
guarda la respuesta de cada evento un instante para que el sondeo de muchos clientes no llegue a la base.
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
        if len(self._cache) > 1000:  # pocos eventos por stack; acota la memoria si llegan ids al azar
            self._cache.clear()
        self._cache[event_id] = (time.monotonic(), body)
        return body
