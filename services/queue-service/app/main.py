"""queue-service: virtual queue, admission and passes (Phase 1)."""
from redis.asyncio import BlockingConnectionPool, Redis

from ticketguard_common.app import create_app
from ticketguard_common.messaging.broker import Publisher
from ticketguard_common.messaging.consumer import Consumer
from ticketguard_common.messaging.redis_stream import RedisOutboxRelay, RedisProcessor

from .api import install_api
from .handlers import make_handlers
from .settings import Settings
from .store import QueueStore
from .topology import QUEUE
from .worker import AdmissionWorker

settings = Settings()


def _client(max_connections: int) -> Redis:
    return Redis.from_pool(BlockingConnectionPool.from_url(
        settings.redis_url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2,
        max_connections=max_connections, timeout=2))


# Separate connections: a peak of requests does not stop the admission nor the relay.
redis, background = _client(settings.redis_max_connections), _client(20)
publisher = Publisher(settings.rabbitmq_url)
store = QueueStore(background, settings)


async def _ready() -> None:
    await redis.ping()


app = create_app(
    settings.service_name, log_level=settings.log_level, checks=[_ready],
    tasks=[
        AdmissionWorker(store).run,
        RedisOutboxRelay(settings.service_name, background, publisher,
                         interval_sec=settings.outbox_interval_sec).run,
        Consumer(settings.rabbitmq_url, QUEUE, RedisProcessor(QUEUE, background),
                 make_handlers(store)).run],
    on_shutdown=[publisher.close, redis.aclose, background.aclose])
install_api(app, QueueStore(redis, settings))
