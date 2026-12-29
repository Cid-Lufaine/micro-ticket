"""Common loop of the outbox relays: publish, confirm, mark."""
import asyncio
import logging

from ..metrics import OUTBOX_LAG, OUTBOX_PUBLISHED
from .broker import Publisher

log = logging.getLogger("ticketguard.outbox")


class BaseRelay:
    def __init__(self, service: str, publisher: Publisher, *, interval_sec: float = 0.2,
                 batch: int = 100):
        self.service, self.publisher = service, publisher
        self.interval, self.batch = interval_sec, batch

    async def flush(self) -> int:
        """Publishes a batch and returns how many. If it fails, the batch stays pending."""
        raise NotImplementedError

    async def lag_seconds(self) -> float:
        raise NotImplementedError

    async def run(self) -> None:
        delay = self.interval
        while True:
            sent = 0
            try:
                sent = await self.flush()
                delay = self.interval
            except Exception as exc:
                delay = min(delay * 2, 5)
                log.warning("Outbox pending: %s: %s", type(exc).__name__, exc)
            try:
                OUTBOX_LAG.labels(self.service).set(await self.lag_seconds())
            except Exception as exc:
                log.warning("The outbox could not be measured: %s", exc)
            OUTBOX_PUBLISHED.labels(self.service).inc(sent)
            if sent < self.batch:
                await asyncio.sleep(delay)
