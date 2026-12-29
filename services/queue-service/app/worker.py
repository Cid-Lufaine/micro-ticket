"""Admission worker: a single active instance (lock in Redis, checked inside each tick)."""
import asyncio
import logging
import time
import uuid

from . import metrics
from .store import EVENTS_KEY, QueueStore

log = logging.getLogger("ticketguard.admission")
GAUGES = (metrics.QUEUE_LENGTH, metrics.ADMITTED_USERS, metrics.ADMISSION_RATE)


class AdmissionWorker:
    def __init__(self, store: QueueStore):
        self.store, self.s = store, store.s
        self.token = str(uuid.uuid4())
        self._since: float | None = None

    async def run(self) -> None:
        try:
            while True:
                start = time.monotonic()
                await self.step()
                await asyncio.sleep(
                    max(0.0, self.s.admission_tick_sec - (time.monotonic() - start)))
        finally:
            self._lost()
            try:
                await self.store.unlock(self.token)
            except Exception:  # without Redis, the lock expires by itself
                pass

    def _lost(self) -> None:
        """Only the owner of the lock publishes the gauges."""
        self._since = None
        for gauge in GAUGES:
            gauge.clear()

    async def step(self) -> bool:
        if not await self.store.lock(self.token):
            if self._since is not None:
                self._lost()
            return False
        if self._since is None:
            self._since = time.monotonic()
            log.info("Admission lock acquired")
        # After a start, the overdue hold.created are consumed first (D4b).
        expire = time.monotonic() - self._since >= self.s.inactivity_grace_sec
        for event in await self.store.redis.smembers(EVENTS_KEY):
            code, *rest = await self.store.tick(self.token, event, expire=expire)
            if code == "LOST":
                self._lost()
                return False
            self._measure(event, *rest)
        return True

    @staticmethod
    def _measure(event, state, admitted, expired, waiting, active, rate) -> None:
        metrics.ADMISSIONS.labels(event).inc(admitted)
        metrics.INACTIVE.labels(event).inc(expired)
        for gauge, value in zip(GAUGES, (waiting, active, rate), strict=True):
            gauge.labels(event).set(value)
            if state == "ENDED":
                gauge.remove(event)
