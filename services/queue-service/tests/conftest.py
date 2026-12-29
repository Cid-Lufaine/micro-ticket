import json
import os
import time
import uuid

import pytest
from redis.asyncio import BlockingConnectionPool, Redis

from app.settings import Settings
from app.store import LOCK_KEY, QueueStore

TOKEN = "test"


class Queue:
    """One event with its queue, on real Redis."""

    def __init__(self, redis, **overrides):
        self.redis, self.event = redis, str(uuid.uuid4())
        self.settings = Settings(redis_url="redis://x", rabbitmq_url="amqp://x", **overrides)
        self.store = QueueStore(redis, self.settings)

    def key(self, name):
        return f"q:{self.event}:{name}"

    async def publish(self, capacity=1000, opens_in=0.0, at=None, message=None, opens_before_ms=None):
        now = time.time()
        return await self.store.published(
            f"processed:{message or uuid.uuid4()}", self.event, capacity,
            int((now + opens_in) * 1000), int((at or now) * 1e6), opens_before_ms)

    async def status(self, status="ON_SALE", opens_in=0.0, at=None, message=None):
        now = time.time()
        return await self.store.status_changed(
            f"processed:{message or uuid.uuid4()}", self.event, status,
            int((now + opens_in) * 1000), int((at or now) * 1e6))

    async def selling(self, capacity=1000):
        await self.publish(capacity)
        await self.status("ON_SALE")

    async def join(self, user=None):
        user = user or str(uuid.uuid4())
        code, entry = await self.store.join(self.event, user)
        return user, code, entry

    async def tick(self, expire=True):
        await self.redis.set(LOCK_KEY, TOKEN)
        return await self.store.tick(TOKEN, self.event, expire=expire)

    async def hold(self, user, pass_id, kind="created", reason="", attempts=0, message=None):
        return await self.store.hold(f"processed:{message or uuid.uuid4()}", self.event, user,
                                     pass_id, kind, reason, attempts)

    async def sold_out(self, sold_out=True, at=None):
        return await self.store.sold_out(f"processed:{uuid.uuid4()}", self.event, sold_out,
                                         int((at or time.time()) * 1e6))

    async def entry(self, user):
        return await self.redis.hgetall(self.key(f"entry:{user}"))

    async def active(self):
        return await self.redis.scard(self.key("admitted"))

    async def outbox(self, kind=None):
        messages = [json.loads(f["envelope"]) for _, f in await self.redis.xrange("q:outbox")]
        return [m for m in messages if kind in (None, m["type"])]


@pytest.fixture
async def redis():
    client = Redis.from_pool(BlockingConnectionPool.from_url(
        os.environ["TEST_REDIS_URL"], decode_responses=True, max_connections=50, timeout=10))
    await client.flushdb()
    yield client
    await client.aclose()


@pytest.fixture
def make(redis):
    return lambda **overrides: Queue(redis, **overrides)
