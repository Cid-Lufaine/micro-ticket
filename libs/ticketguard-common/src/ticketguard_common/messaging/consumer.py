"""Consumidor idempotente: ack manual tras el commit, reintentos 1/5/30 s y DLQ."""
import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import aio_pika
from aio_pika import DeliveryMode, Message
from aio_pika.abc import AbstractIncomingMessage
from pydantic import ValidationError

from ..context import correlation_id
from ..metrics import DLQ_DEPTH, MESSAGES
from .broker import PUBLISH_TIMEOUT_SEC, RETRY_DELAYS_SEC, dlq, retry_queue
from .envelope import Envelope

log = logging.getLogger("ticketguard.consumer")
RETRY_HEADER = "x-ticketguard-retry"


class PermanentError(Exception):
    """El mensaje nunca podrá procesarse: va directo a la DLQ."""


class Consumer:
    def __init__(self, url: str, queue: str, processor: Any, handlers: Mapping[str, Callable],
                 *, prefetch: int = 10, delays: Sequence[int] = RETRY_DELAYS_SEC):
        self.url, self.queue, self.processor = url, queue, processor
        self.handlers, self.prefetch, self.delays = dict(handlers), prefetch, tuple(delays)

    async def run(self) -> None:
        # connect (no robust): si se cae, supervise() reinicia run().
        connection = await aio_pika.connect(self.url, timeout=PUBLISH_TIMEOUT_SEC)
        async with connection:
            channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
            await channel.set_qos(prefetch_count=self.prefetch)
            queue = await channel.get_queue(self.queue, ensure=True)

            async def on_message(message: AbstractIncomingMessage) -> None:
                await self._on_message(channel, message)

            await queue.consume(on_message)
            log.info("Consumiendo", extra={"queue": self.queue})
            while True:
                if connection.is_closed or channel.is_closed:
                    raise ConnectionError("conexión con el broker cerrada")
                discarded = await channel.get_queue(dlq(self.queue), ensure=True)
                DLQ_DEPTH.labels(self.queue).set(discarded.declaration_result.message_count)
                await asyncio.sleep(5)

    async def _on_message(self, channel, message: AbstractIncomingMessage) -> None:
        kind, token = "invalid", None
        try:
            try:
                envelope = Envelope.model_validate_json(message.body)
                kind = envelope.type if envelope.type in self.handlers else "unknown"
                token = correlation_id.set(envelope.correlation_id)
                if kind == "unknown":
                    raise PermanentError(f"tipo sin manejador: {envelope.type}")
                if envelope.schema_version != 1:
                    raise PermanentError(f"schema_version {envelope.schema_version}")
                fresh = await self.processor.process(envelope, self.handlers[envelope.type])
                result = "processed" if fresh else "duplicate"
                log.info(result, extra={"message_id": str(envelope.event_id), "message_type": kind})
            except (ValidationError, PermanentError) as exc:
                result = "dead"
                await self._forward(channel, message, dlq(self.queue), exc)
            except Exception as exc:
                result = await self._retry(channel, message, exc)
            await message.ack()
            MESSAGES.labels(self.queue, kind, result).inc()
        except Exception:
            # No se pudo reenviar ni confirmar: el broker lo reentregará.
            log.exception("Mensaje devuelto al broker", extra={"queue": self.queue})
            if not channel.is_closed:
                await asyncio.sleep(1)
                await message.nack(requeue=True)
        finally:
            if token is not None:
                correlation_id.reset(token)

    async def _retry(self, channel, message, exc: Exception) -> str:
        done = int((message.headers or {}).get(RETRY_HEADER, 0))
        if done < len(self.delays):
            target = retry_queue(self.queue, self.delays[done])
            await self._forward(channel, message, target, exc, done + 1)
            return "retry"
        await self._forward(channel, message, dlq(self.queue), exc, done)
        return "dead"

    async def _forward(self, channel, message, target: str, exc: Exception, retry: int = 0) -> None:
        # Solo el tipo: el texto de la excepción puede incluir el cuerpo (p. ej. pass_id).
        log.warning("%s → %s: %s", message.message_id, target, type(exc).__name__,
                    extra={"queue": self.queue, "retry": retry})
        async with asyncio.timeout(PUBLISH_TIMEOUT_SEC):
            await channel.default_exchange.publish(Message(
                message.body, content_type="application/json", delivery_mode=DeliveryMode.PERSISTENT,
                message_id=message.message_id, correlation_id=message.correlation_id,
                type=message.type, headers={RETRY_HEADER: retry}), target, mandatory=True)
