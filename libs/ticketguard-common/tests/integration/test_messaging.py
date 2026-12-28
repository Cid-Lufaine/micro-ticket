"""Contra PostgreSQL, Redis y RabbitMQ reales (compose.test.yaml)."""
import asyncio
import os
import uuid

import aio_pika
import pytest
from redis.asyncio import Redis
from sqlalchemy import MetaData, func, select, text

from ticketguard_common.db import make_engine, make_sessions
from ticketguard_common.messaging import sql
from ticketguard_common.messaging.broker import EXCHANGE, RETRY_DELAYS_SEC, Publisher, dlq, retry_queue
from ticketguard_common.messaging.consumer import Consumer, PermanentError
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.redis_stream import (LUA_DEDUP, LUA_OUTBOX_ADD, RedisOutboxRelay,
                                                       RedisProcessor)

AMQP, DB, REDIS = (os.environ[k] for k in ("TEST_AMQP_URL", "TEST_DB_URL", "TEST_REDIS_URL"))
DEAD_AMQP = "amqp://x:x@127.0.0.1:1/"


def envelope(kind, **data):
    return Envelope(type=kind, producer="prueba", data=data)


async def declare_queue(channel, name, keys, delays=RETRY_DELAYS_SEC):
    """Colas efímeras de prueba, con la misma forma que definitions.json."""
    queue = await channel.declare_queue(name, durable=True)
    await channel.declare_queue(dlq(name), durable=True)
    for d in delays:
        await channel.declare_queue(retry_queue(name, d), durable=True, arguments={
            "x-message-ttl": d * 1000, "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": name})
    for key in keys:
        await queue.bind(EXCHANGE, key)


async def eventually(check, timeout=15):
    async with asyncio.timeout(timeout):
        while not await check():
            await asyncio.sleep(0.05)


@pytest.fixture
async def sessions():
    engine, meta = make_engine(DB), MetaData()
    sql.outbox_table(meta)
    sql.processed_messages_table(meta)
    async with engine.begin() as conn:
        await conn.run_sync(meta.drop_all)
        await conn.run_sync(meta.create_all)
        await conn.execute(text("DROP TABLE IF EXISTS effects"))
        await conn.execute(text("CREATE TABLE effects (message_id uuid)"))
    yield make_sessions(engine)
    await engine.dispose()


@pytest.fixture
async def redis():
    client = Redis.from_url(REDIS, decode_responses=True)
    await client.flushdb()
    yield client
    await client.aclose()


@pytest.fixture
async def publisher():
    p = Publisher(AMQP)
    yield p
    await p.close()


@pytest.fixture
async def channel():
    async with await aio_pika.connect(AMQP) as conn:
        yield await conn.channel()


@pytest.fixture
def names():
    suffix = uuid.uuid4().hex[:8]
    return f"test-{suffix}", f"test.x{suffix}"


async def count(sessions, table):
    async with sessions() as s:
        return (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar()


async def effect(session, env):
    await session.execute(text("INSERT INTO effects VALUES (:i)"), {"i": env.event_id})


async def depth(channel, name):
    queue = await channel.declare_queue(name, durable=True)
    return queue.declaration_result.message_count


class running:
    """Declara la cola, arranca el consumidor y lo detiene al salir."""

    def __init__(self, consumer, channel):
        self.consumer, self.channel = consumer, channel

    async def __aenter__(self):
        c = self.consumer
        await declare_queue(self.channel, c.queue, list(c.handlers), c.delays)
        self.task = asyncio.create_task(c.run())

    async def __aexit__(self, *_):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


async def test_outbox_sql_hasta_processed_messages(sessions, publisher, channel, names):
    queue, kind = names
    consumer = Consumer(AMQP, queue, sql.SqlProcessor(queue, sessions), {kind: effect})
    async with running(consumer, channel):
        async with sessions.begin() as s:
            await sql.add_to_outbox(s, envelope(kind))
        relay = sql.SqlOutboxRelay("p", sessions, publisher)
        assert await relay.lag_seconds() >= 0
        assert await relay.flush() == 1
        assert await relay.flush() == 0
        assert await relay.lag_seconds() == 0

        async def done():
            return await count(sessions, "processed_messages") == 1
        await eventually(done)
        assert await count(sessions, "effects") == 1


async def test_rollback_no_deja_mensaje(sessions):
    with pytest.raises(RuntimeError):
        async with sessions.begin() as s:
            await sql.add_to_outbox(s, envelope("a.b"))
            raise RuntimeError
    assert await count(sessions, "outbox") == 0


async def test_sin_broker_el_outbox_acumula_y_luego_publica(sessions, publisher):
    async with sessions.begin() as s:
        await sql.add_to_outbox(s, envelope("a.b"))
    with pytest.raises(OSError):
        await sql.SqlOutboxRelay("p", sessions, Publisher(DEAD_AMQP)).flush()
    async with sessions() as s:
        pending = (select(func.count()).select_from(sql.OUTBOX)
                   .where(sql.OUTBOX.c.published_at.is_(None)))
        assert (await s.execute(pending)).scalar() == 1
    assert await sql.SqlOutboxRelay("p", sessions, publisher).flush() == 1


async def test_dos_relays_concurrentes_no_duplican(sessions, channel, names):
    queue, kind = names
    await declare_queue(channel, queue, [kind])
    async with sessions.begin() as s:
        for _ in range(150):
            await sql.add_to_outbox(s, envelope(kind))
    relays = [sql.SqlOutboxRelay("p", sessions, Publisher(AMQP)) for _ in range(2)]
    for _ in range(3):
        await asyncio.gather(*(r.flush() for r in relays))
    assert await depth(channel, queue) == 150
    for r in relays:
        await r.publisher.close()


async def test_duplicados_concurrentes_un_solo_efecto(sessions):
    processor, env = sql.SqlProcessor("c", sessions), envelope("a.b")
    results = await asyncio.gather(*(processor.process(env, effect) for _ in range(10)))
    assert sorted(results) == [False] * 9 + [True]
    assert await count(sessions, "effects") == 1


async def test_reintenta_y_un_fallo_no_marca_procesado(sessions, publisher, channel, names):
    queue, kind = names
    seen = []

    async def flaky(session, env):
        await effect(session, env)
        seen.append(asyncio.get_running_loop().time())
        if len(seen) < 3:
            raise RuntimeError("transitorio")

    consumer = Consumer(AMQP, queue, sql.SqlProcessor(queue, sessions), {kind: flaky}, delays=(1, 2))
    async with running(consumer, channel):
        await publisher.publish([envelope(kind)], mandatory=True)

        async def done():
            return await count(sessions, "effects") == 1
        await eventually(done)
        assert len(seen) == 3
        assert seen[1] - seen[0] >= 0.9 and seen[2] - seen[1] >= 1.9
        assert await depth(channel, dlq(queue)) == 0


async def test_agotados_los_reintentos_va_a_dlq(sessions, publisher, channel, names):
    queue, kind = names
    calls = []

    async def broken(session, env):
        calls.append(1)
        raise RuntimeError

    consumer = Consumer(AMQP, queue, sql.SqlProcessor(queue, sessions), {kind: broken}, delays=(1,))
    async with running(consumer, channel):
        await publisher.publish([envelope(kind)], mandatory=True)

        async def dead():
            return await depth(channel, dlq(queue)) == 1
        await eventually(dead)
        assert len(calls) == 2 and await count(sessions, "processed_messages") == 0


async def test_permanente_o_ilegible_va_directo_a_dlq(sessions, publisher, channel, names):
    queue, kind = names

    async def reject(session, env):
        raise PermanentError

    consumer = Consumer(AMQP, queue, sql.SqlProcessor(queue, sessions), {kind: reject})
    async with running(consumer, channel):
        await publisher.publish([envelope(kind)], mandatory=True)
        await channel.default_exchange.publish(aio_pika.Message(b"{no json"), queue)

        async def dead():
            return await depth(channel, dlq(queue)) == 2
        await eventually(dead, 5)


async def test_mandatory_detecta_que_nadie_escucha(publisher, names):
    with pytest.raises(aio_pika.exceptions.DeliveryError):
        await publisher.publish([envelope(names[1])], mandatory=True)
    await publisher.publish([envelope(names[1])])  # sin mandatory se descarta sin error


async def test_outbox_redis_atomico_con_relay(redis, publisher, channel, names):
    queue, kind = names
    await declare_queue(channel, queue, [kind])
    script = f"redis.call('SET', KEYS[1], 'ADMITTED') {LUA_OUTBOX_ADD.format(key=2, arg=1)} return 'OK'"
    await redis.eval(script, 2, "estado", "q:outbox", envelope(kind).model_dump_json())
    relay = RedisOutboxRelay("q", redis, publisher)
    assert await relay.lag_seconds() >= 0
    assert await relay.flush() == 1
    assert await relay.flush() == 0
    assert await redis.xlen("q:outbox") == 0 and await depth(channel, queue) == 1


async def test_relay_redis_recupera_lo_entregado_sin_confirmar(redis, publisher, channel, names):
    queue, kind = names
    await declare_queue(channel, queue, [kind])
    await redis.xadd("q:outbox", {"envelope": envelope(kind).model_dump_json()})
    relay = RedisOutboxRelay("q", redis, publisher, reclaim_idle_ms=0)
    await redis.xgroup_create("q:outbox", "relay", id="0")
    await redis.xreadgroup("relay", "relay-muerto", {"q:outbox": ">"})
    assert await relay.flush() == 1
    assert await depth(channel, queue) == 1


async def test_dedup_redis_concurrente(redis):
    processor, env = RedisProcessor("c", redis), envelope("a.b")
    script = LUA_DEDUP.format(key=1) + " redis.call('INCR', KEYS[2]) return 'OK'"

    async def handler(r, e, key):
        await r.eval(script, 2, key, "efectos")

    await asyncio.gather(*(processor.process(env, handler) for _ in range(20)))
    assert await redis.get("efectos") == "1"
    assert await processor.process(env, handler) is False


async def test_definitions_conserva_mensajes_sin_consumidor(publisher, channel):
    """Nadie ha arrancado un consumidor: el mensaje espera en las colas del broker."""
    queues = ("queue-service.events", "reservation-service.events")
    for q in queues:
        await (await channel.get_queue(q)).purge()
    await publisher.publish([envelope("event.published")])
    for q in queues:
        assert await depth(channel, q) == 1
        await (await channel.get_queue(q)).purge()
