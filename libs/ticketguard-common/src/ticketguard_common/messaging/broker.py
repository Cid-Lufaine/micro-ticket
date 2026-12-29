"""RabbitMQ topology (names) and publishing with publisher confirms."""
import asyncio
from collections.abc import Sequence

import aio_pika
from aio_pika import DeliveryMode, Message
from aio_pika.abc import AbstractChannel, AbstractExchange

from .envelope import Envelope

EXCHANGE = "ticketguard.events"
RETRY_DELAYS_SEC = (1, 5, 30)
PUBLISH_TIMEOUT_SEC = 5


def retry_queue(queue: str, delay: int) -> str:
    return f"{queue}.retry.{delay}s"


def dlq(queue: str) -> str:
    return f"{queue}.dlq"


async def get_exchange(channel: AbstractChannel) -> AbstractExchange:
    """Passive: the broker creates the exchange, queues, bindings and DLQs from definitions.json."""
    return await channel.get_exchange(EXCHANGE, ensure=True)


def to_message(envelope: Envelope) -> Message:
    return Message(
        envelope.model_dump_json().encode(), content_type="application/json",
        delivery_mode=DeliveryMode.PERSISTENT, message_id=str(envelope.event_id),
        correlation_id=envelope.correlation_id, type=envelope.type, app_id=envelope.producer)


class Publisher:
    """Reconnects on demand. `ensure()` fails fast if the broker is not there."""

    def __init__(self, url: str):
        self._url = url
        self._connection = None
        self._exchange: AbstractExchange | None = None

    async def ensure(self) -> None:
        if (self._connection is not None and not self._connection.is_closed
                and self._exchange is not None and not self._exchange.channel.is_closed):
            return
        await self.close()
        self._connection = await aio_pika.connect(self._url, timeout=PUBLISH_TIMEOUT_SEC)
        channel = await self._connection.channel(publisher_confirms=True, on_return_raises=True)
        self._exchange = await get_exchange(channel)

    async def publish(self, envelopes: Sequence[Envelope], *, mandatory: bool = False) -> None:
        """Returns only when the broker has confirmed all of them. mandatory requires a bound queue."""
        await self.ensure()
        try:
            async with asyncio.timeout(PUBLISH_TIMEOUT_SEC):
                await asyncio.gather(*(
                    self._exchange.publish(to_message(e), e.type, mandatory=mandatory)
                    for e in envelopes))
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        connection, self._connection, self._exchange = self._connection, None, None
        if connection is not None and not connection.is_closed:
            try:
                async with asyncio.timeout(2):
                    await connection.close()
            except Exception:  # the connection was already broken
                pass
