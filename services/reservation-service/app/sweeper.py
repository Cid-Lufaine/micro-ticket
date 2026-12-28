"""Barrido de retenciones vencidas o de eventos cancelados (UC21, M8). Corre en todas las instancias."""
import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import closing, metrics
from .settings import Settings
from .tickets import cancel_tickets

log = logging.getLogger("ticketguard.sweeper")
BATCH = 100
PURGE_EVERY = 720  # pasadas: una por hora
# SKIP LOCKED: si la reserva o su pase están en uso, se reintenta en la siguiente pasada.
# El plazo de PAYING lo vigila el reconciliador.
DUE = text(
    "SELECT r.id, r.status, e.sale_status = 'CANCELLED' AS cancelled FROM reservations r "
    "JOIN admissions a ON a.pass_id = r.pass_id JOIN events e ON e.event_id = r.event_id "
    "WHERE (r.status = 'ACTIVE' AND r.expires_at <= clock_timestamp()) "
    "OR (r.status IN ('ACTIVE','PAYING') AND e.sale_status = 'CANCELLED') "
    "ORDER BY r.expires_at LIMIT :n FOR NO KEY UPDATE OF r, a SKIP LOCKED")
# (estado, evento cancelado) → estado final y motivo. Un cobro que termine después se reembolsa.
CLOSE = {("ACTIVE", True): ("CANCELLED", "EVENT_CANCELLED"),
         ("ACTIVE", False): ("EXPIRED", "EXPIRED"),
         ("PAYING", True): ("CANCELLED", "EVENT_CANCELLED")}

# R15: sold tickets of a cancelled event. Swept rather than cancelled by the message handler: a payment confirmed
# while event.status_changed was being applied is caught by the next pass, and a large event goes in batches.
SOLD = text(
    "SELECT t.id FROM events e JOIN tickets t ON t.event_id = e.event_id AND t.status = 'ISSUED' "
    "WHERE e.sale_status = 'CANCELLED' ORDER BY t.id LIMIT :n FOR UPDATE OF t SKIP LOCKED")


class Sweeper:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings):
        self.sessions, self.s = sessions, settings
        self._passes = 0

    async def run(self) -> None:
        while True:
            while await self.step() == BATCH:
                pass
            while await self.cancel_sold() == BATCH:
                pass
            await self.measure()
            if self._passes % PURGE_EVERY == 0:
                await self.purge()
            self._passes += 1
            await asyncio.sleep(self.s.expiry_sweep_interval_sec)

    async def step(self) -> int:
        messages = []
        async with self.sessions.begin() as session:
            due = (await session.execute(DUE, {"n": BATCH})).all()
            for (source, cancelled), (status, reason) in CLOSE.items():
                ids = [r.id for r in due if (r.status, r.cancelled) == (source, cancelled)]
                if ids:
                    messages += await closing.release(
                        session, ids, status, reason, source=source,
                        order_status="EXPIRED_UNPAID", max_attempts=self.s.max_failed_attempts)
        closing.count(messages)
        if messages:
            log.info("%d retenciones terminadas", len(messages))
        return len(due)

    async def cancel_sold(self) -> int:
        """R15: one ticket.cancelled per ticket, for payment-service to refund."""
        async with self.sessions.begin() as session:
            ids = (await session.execute(SOLD, {"n": BATCH})).scalars().all()
            cancelled = await cancel_tickets(session, ids, "EVENT_CANCELLED") if ids else 0
        if cancelled:
            log.info("%d tickets of cancelled events cancelled", cancelled)
        return len(ids)

    async def measure(self) -> None:
        async with self.sessions() as session:
            holds = (await session.execute(text(
                "SELECT event_id, count(*) FROM reservations "
                "WHERE status IN ('ACTIVE','PAYING') GROUP BY 1"))).all()
            sold = (await session.execute(text(
                "SELECT event_id, count(*) FROM tickets WHERE status = 'ISSUED' GROUP BY 1"))).all()
            refunds = (await session.execute(text(
                "SELECT count(*) FROM orders WHERE refund_status = 'REQUESTED'"))).scalar_one()
        for gauge, rows in ((metrics.HOLDS_ACTIVE, holds), (metrics.SEATS_SOLD, sold)):
            gauge.clear()
            for event, n in rows:
                gauge.labels(str(event)).set(n)
        metrics.REFUNDS_PENDING.set(refunds)

    async def purge(self) -> None:
        async with self.sessions.begin() as session:
            await session.execute(text(
                "DELETE FROM idempotency_keys WHERE created_at < now() - interval '24 hours'"))
