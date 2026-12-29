"""catalog-service: cities, venues, events, prices and the availability read view (SAD 2.2)."""
import asyncio
from pathlib import Path

from redis.asyncio import Redis
from sqlalchemy import text

from ticketguard_common.app import create_app
from ticketguard_common.db import (install_db_error_handlers, make_engine, make_sessions,
                                   migration_check)
from ticketguard_common.messaging.broker import Publisher
from ticketguard_common.messaging.consumer import Consumer
from ticketguard_common.messaging.sql import SqlOutboxRelay, SqlProcessor

from .api import install_api
from .availability import AvailabilityCache
from .events import EventService
from .settings import Settings
from .topology import QUEUE

MIGRATIONS = Path(__file__).parent / "migrations"

settings = Settings()
engine = make_engine(settings.database_url, pool_size=settings.db_pool_api)
background = make_engine(settings.database_url, pool_size=settings.db_pool_background)
sessions, background_sessions = make_sessions(engine), make_sessions(background)
publisher = Publisher(settings.rabbitmq_url)
redis = Redis.from_url(settings.redis_url, socket_timeout=settings.redis_timeout_sec,
                       socket_connect_timeout=settings.redis_timeout_sec, decode_responses=True)
cache = AvailabilityCache(redis)

events = EventService(sessions)
closer = EventService(background_sessions)


async def close_started_events() -> None:
    """CLOSED is automatic (SAD 2.3): events that have started stop selling."""
    while True:
        while await closer.close_started() == 100:
            pass
        await asyncio.sleep(settings.close_interval_sec)


async def purge_messages() -> None:
    """Availability is refreshed every few seconds. Forgetting its old message ids is safe: a repeated message
    has an old version and is ignored."""
    while True:
        async with background_sessions.begin() as session:
            await session.execute(text(
                "DELETE FROM processed_messages WHERE type IN ('availability.changed','availability.snapshot') "
                "AND processed_at < now() - interval '1 day'"))
        await asyncio.sleep(3600)


app = create_app(
    settings.service_name, log_level=settings.log_level,
    # Neither the broker nor redis-cache: without them browsing still works (SAD 4.3).
    checks=[migration_check(engine, MIGRATIONS)],
    tasks=[SqlOutboxRelay(settings.service_name, background_sessions, publisher,
                          interval_sec=settings.outbox_interval_sec).run,
           Consumer(settings.rabbitmq_url, QUEUE, SqlProcessor(QUEUE, background_sessions),
                    {"availability.changed": cache.on_changed,
                     "availability.snapshot": cache.on_snapshot}).run,
           close_started_events, purge_messages],
    on_shutdown=[publisher.close, redis.aclose, engine.dispose, background.dispose])
install_db_error_handlers(app)
install_api(app, sessions, events, cache, settings.availability_stale_sec, settings.availability_memory_sec)
