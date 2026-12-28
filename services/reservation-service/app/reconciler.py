"""Reconciliación de pagos inciertos (UC22, S2). Corre en todas las instancias.

Tres tareas separadas para que una consulta lenta a payment no retrase el vencimiento (M12). Las filas se
toman con SKIP LOCKED y un plazo (next_check_at); la llamada HTTP se hace sin transacción abierta.
"""
import asyncio
import logging
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import closing, metrics
from .payments import PaymentClient
from .settings import Settings
from .settlement import settle

log = logging.getLogger("ticketguard.reconciler")
BATCH = 20


class Reconciler:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], client: PaymentClient,
                 settings: Settings):
        self.sessions, self.client, self.s = sessions, client, settings

    async def run_checks(self) -> None:
        while True:
            if await self.check() < BATCH:
                await asyncio.sleep(min(1, self.s.reconcile_interval_sec))

    async def run_expiry(self) -> None:
        while True:
            if await self.expire() < BATCH:
                await asyncio.sleep(self.s.paying_expiry_interval_sec)

    async def run_refunds(self) -> None:
        while True:
            if await self.refund() < BATCH:
                await asyncio.sleep(1)

    async def check(self) -> int:
        """Consulta por clave cada 10 s. También recoge las órdenes de una instancia caída."""
        async with self.sessions.begin() as session:
            due = (await session.execute(text(
                "UPDATE orders SET status = 'PAYMENT_UNCERTAIN', "
                "uncertain_at = coalesce(uncertain_at, clock_timestamp()), "
                "next_check_at = clock_timestamp() + :wait WHERE id IN ("
                "SELECT id FROM orders WHERE status IN ('PENDING_PAYMENT','PAYMENT_UNCERTAIN') "
                "AND next_check_at <= clock_timestamp() ORDER BY next_check_at LIMIT :n "
                "FOR NO KEY UPDATE SKIP LOCKED) RETURNING id"),
                {"n": BATCH, "wait": timedelta(seconds=self.s.reconcile_interval_sec)}
                )).scalars().all()
        found = await asyncio.gather(*(self.client.find(o) for o in due))
        for order_id, payment in zip(due, found, strict=True):
            if payment is None or not payment.decided:
                continue  # sin respuesta o PENDING: se repite hasta la fecha límite
            async with self.sessions.begin() as session:
                messages = await settle(session, order_id, payment,
                                        max_attempts=self.s.max_failed_attempts)
            closing.count(messages)
            log.info("Orden reconciliada: %s", payment.status, extra={"order_id": str(order_id)})
        return len(due)

    async def expire(self) -> int:
        """S2 6c: se agotó el plazo sin respuesta. No cuenta como intento (R10)."""
        async with self.sessions.begin() as session:
            due = (await session.execute(text(
                "SELECT r.id FROM reservations r JOIN admissions a ON a.pass_id = r.pass_id "
                "WHERE r.status = 'PAYING' AND r.expires_at <= clock_timestamp() "
                "ORDER BY r.expires_at LIMIT :n FOR NO KEY UPDATE OF r, a SKIP LOCKED"),
                {"n": BATCH})).scalars().all()
            messages = await closing.release(
                session, due, "EXPIRED", "PLATFORM_FAILURE", source="PAYING",
                order_status="EXPIRED_UNPAID", max_attempts=self.s.max_failed_attempts)
        closing.count(messages)
        return len(due)

    async def refund(self) -> int:
        """Reembolsos anotados por settlement. payment los hace idempotentes."""
        async with self.sessions.begin() as session:
            due = (await session.execute(text(
                "UPDATE orders SET refund_next_at = clock_timestamp() + :wait WHERE id IN ("
                "SELECT id FROM orders WHERE refund_status = 'REQUESTED' "
                "AND refund_next_at <= clock_timestamp() ORDER BY refund_next_at LIMIT :n "
                "FOR NO KEY UPDATE SKIP LOCKED) RETURNING id, payment_id"),
                {"n": BATCH, "wait": timedelta(seconds=self.s.refund_retry_sec)})).all()
        done = await asyncio.gather(*(self.client.refund(o.payment_id) for o in due))
        ids = [o.id for o, ok in zip(due, done, strict=True) if ok]
        if ids:
            async with self.sessions.begin() as session:
                changed = (await session.execute(text(
                    "UPDATE orders SET refund_status = 'DONE' WHERE id = ANY(:ids) "
                    "AND refund_status = 'REQUESTED' RETURNING id"), {"ids": ids})).all()
            metrics.REFUNDS.inc(len(changed))
        return len(due)
