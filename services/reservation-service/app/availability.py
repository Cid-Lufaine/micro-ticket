"""availability.changed agrupado por zona cada 1 s y availability.snapshot al arrancar (SAD 3.4).

The snapshot is repeated for events with nothing new for availability_refresh_sec: catalog marks as stale what is
older than 30 s (S4), so silence has to mean that reservation is down, not that nobody bought.
"""
import asyncio
import time
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

from .closing import PRODUCER
from .holds import iso
from .settings import Settings

PURGE_EVERY_SEC = 600
LOCK = 727462  # un publicador a la vez: versión y recuento van en el mismo orden


class AvailabilityPublisher:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings):
        self.sessions, self.s = sessions, settings

    async def run(self) -> None:
        await self.snapshot()
        purge_at = 0.0
        while True:
            await self.flush()
            await self.snapshot(quiet_only=True)
            if time.monotonic() >= purge_at:
                await self.purge()
                purge_at = time.monotonic() + PURGE_EVERY_SEC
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

    async def snapshot(self, *, quiet_only: bool = False) -> int:
        """Announces every zone of the open events; quiet_only, just the events with a zone not announced lately.
        announced_at is shared by the instances, so each event is refreshed once and not once per instance."""
        async with self.sessions.begin() as session:
            await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK})
            rows = (await session.execute(text(
                "SELECT event_id, zone_id FROM zones z JOIN events e USING (event_id) "
                "WHERE sale_status NOT IN ('CANCELLED','CLOSED') AND (NOT :quiet OR EXISTS ("
                "SELECT 1 FROM zones q WHERE q.event_id = e.event_id AND (q.announced_at IS NULL "
                "OR q.announced_at < clock_timestamp() - CAST(:every AS interval)))) ORDER BY 1, 2"),
                {"quiet": quiet_only, "every": timedelta(seconds=self.s.availability_refresh_sec)})).all()
            events: dict = {}
            for event, zone in rows:
                events.setdefault(event, []).append(await self._zone(session, event, zone))
            for event, zones in events.items():
                await add_to_outbox(session, Envelope(
                    type="availability.snapshot", producer=PRODUCER,
                    data={"event_id": str(event), "zones": zones}))
        return len(events)

    async def purge(self) -> None:
        """Availability already sent is worthless after a while and is by far the most frequent message."""
        async with self.sessions.begin() as session:
            await session.execute(text(
                "DELETE FROM outbox WHERE type IN ('availability.changed','availability.snapshot') "
                "AND published_at < now() - interval '1 hour'"))

    @staticmethod
    async def _zone(session, event, zone) -> dict:
        args = {"e": event, "z": zone}
        version = (await session.execute(text(
            "UPDATE zones SET version = version + 1, announced_at = clock_timestamp() WHERE event_id = :e AND zone_id = :z "
            "RETURNING version"), args)).scalar_one()
        # Consulta posterior: su vista incluye todo lo anotado que se acaba de borrar.
        r = (await session.execute(text(
            "SELECT count(*) FILTER (WHERE status = 'FREE') AS available, "
            "count(*) FILTER (WHERE status = 'HELD') AS held, "
            "count(*) FILTER (WHERE status = 'SOLD') AS sold, statement_timestamp() AS at, "
            "coalesce(array_agg(seat_id ORDER BY seat_id) FILTER (WHERE status <> 'FREE'), '{}') AS unavailable "
            "FROM seats WHERE event_id = :e AND zone_id = :z"), args)).one()
        return {"zone_id": zone, "available": r.available, "held": r.held, "sold": r.sold,
                "version": version, "as_of": iso(r.at), "unavailable": r.unavailable}
