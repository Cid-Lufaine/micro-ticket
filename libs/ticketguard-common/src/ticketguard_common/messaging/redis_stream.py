"""Outbox in a Redis Stream (D2) and deduplication in Redis for queue-service."""
import socket
import time
from collections.abc import Awaitable, Callable

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from .broker import Publisher
from .envelope import Envelope
from .relay import BaseRelay

OUTBOX_KEY = "q:outbox"
PROCESSED_TTL_SEC = 7 * 24 * 3600

# Use inside the Lua script that changes the state: XADD in the same atomic run.
LUA_OUTBOX_ADD = "redis.call('XADD', KEYS[{key}], '*', 'envelope', ARGV[{arg}])"
# First line of a consumer's script: drops duplicates in the same atomic run.
LUA_DEDUP = (
    "if not redis.call('SET', KEYS[{key}], '1', 'NX', 'EX', " + str(PROCESSED_TTL_SEC) + ") "
    "then return 'DUPLICATE' end")

RedisHandler = Callable[[Redis, Envelope, str], Awaitable[None]]


class RedisProcessor:
    """The handler receives the deduplication key and MUST mark it in its script with LUA_DEDUP.

    The check before it only saves work; the guarantee comes from the script."""

    def __init__(self, consumer: str, redis: Redis):
        self.consumer, self.redis = consumer, redis

    def key(self, envelope: Envelope) -> str:
        return f"processed_messages:{self.consumer}:{envelope.event_id}"

    async def process(self, envelope: Envelope, handler: RedisHandler) -> bool:
        key = self.key(envelope)
        if await self.redis.exists(key):
            return False
        await handler(self.redis, envelope, key)
        return True


class RedisOutboxRelay(BaseRelay):
    """Needs a Redis client with decode_responses=True."""

    def __init__(self, service: str, redis: Redis, publisher: Publisher, *,
                 key: str = OUTBOX_KEY, reclaim_idle_ms: int = 5000, **kwargs):
        super().__init__(service, publisher, **kwargs)
        self.redis, self.key, self.reclaim_idle_ms = redis, key, reclaim_idle_ms
        self.group, self.consumer = "relay", socket.gethostname()

    async def _read(self) -> list:
        # First what was delivered and not confirmed (relay or broker down), then the new ones.
        claimed = (await self.redis.xautoclaim(
            self.key, self.group, self.consumer, self.reclaim_idle_ms, count=self.batch))[1]
        if claimed:
            return claimed
        fresh = await self.redis.xreadgroup(
            self.group, self.consumer, {self.key: ">"}, count=self.batch)
        return fresh[0][1] if fresh else []

    async def flush(self) -> int:
        await self.publisher.ensure()
        try:
            entries = await self._read()
        except ResponseError as exc:
            if "NOGROUP" not in str(exc):
                raise
            await self.redis.xgroup_create(self.key, self.group, id="0", mkstream=True)
            entries = await self._read()
        if entries:
            await self.publisher.publish(
                [Envelope.model_validate_json(fields["envelope"]) for _, fields in entries])
            ids = [entry_id for entry_id, _ in entries]
            async with self.redis.pipeline(transaction=True) as pipe:
                await pipe.xack(self.key, self.group, *ids).xdel(self.key, *ids).execute()
        return len(entries)

    async def lag_seconds(self) -> float:
        oldest = await self.redis.xrange(self.key, count=1)
        return max(0.0, time.time() - int(oldest[0][0].split("-")[0]) / 1000) if oldest else 0.0
