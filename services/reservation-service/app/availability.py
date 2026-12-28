"""availability.changed agrupado por zona cada 1 s y availability.snapshot al arrancar (SAD 3.4)."""
import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

from .closing import PRODUCER
from .holds import iso
from .settings import Settings

LOCK = 727462  # un publicador a la vez: versión y recuento van en el mismo orden


class AvailabilityPublisher:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings):
        self.sessions, self.s = sessions, settings

    async def run(self) -> None:
        await self.snapshot()
        while True:
            await self.flush()
            await asyncio.sleep(self.s.availability_interval_sec)

    async def flush(self) -> int:
        async with self.sessions.begin() as session:
            if not (await session.execute(text("SELECT pg_try_advisory_xact_lock(:k)"),
                                          {"k": LOCK})).scalar():
                return 0
            rows = (await session.execute(text(
                "DELETE FROM availability_changes RETURNING event_id, zone_id"))).all()
            changed = sorted({tuple(r) for r in rows})
            for event, zone in changed:
                data = await self._zone(session, event, zone)
                await add_to_outbox(session, Envelope(
                    type="availability.changed", producer=PRODUCER,
                    data={"event_id": str(event), **data}))
        return len(changed)

    async def snapshot(self) -> None:
        async with self.sessions.begin() as session:
            await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK})
            rows = (await session.execute(text(
                "SELECT event_id, zone_id FROM zones JOIN events USING (event_id) "
                "WHERE sale_status NOT IN ('CANCELLED','CLOSED') ORDER BY 1, 2"))).all()
            events: dict = {}
            for event, zone in rows:
                events.setdefault(event, []).append(await self._zone(session, event, zone))
            for event, zones in events.items():
                await add_to_outbox(session, Envelope(
                    type="availability.snapshot", producer=PRODUCER,
                    data={"event_id": str(event), "zones": zones}))

    @staticmethod
    async def _zone(session, event, zone) -> dict:
        args = {"e": event, "z": zone}
        version = (await session.execute(text(
            "UPDATE zones SET version = version + 1 WHERE event_id = :e AND zone_id = :z "
            "RETURNING version"), args)).scalar_one()
        # Consulta posterior: su vista incluye todo lo anotado que se acaba de borrar.
        r = (await session.execute(text(
            "SELECT count(*) FILTER (WHERE status = 'FREE') AS available, "
            "count(*) FILTER (WHERE status = 'HELD') AS held, "
            "count(*) FILTER (WHERE status = 'SOLD') AS sold, statement_timestamp() AS at "
            "FROM seats WHERE event_id = :e AND zone_id = :z"), args)).one()
        return {"zone_id": zone, "available": r.available, "held": r.held, "sold": r.sold,
                "version": version, "as_of": iso(r.at)}
