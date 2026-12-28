"""profile-service: personal data, friends and friend requests (SAD 2.2)."""
from pathlib import Path

from ticketguard_common.app import create_app
from ticketguard_common.db import install_db_error_handlers, migration_check
from ticketguard_common.messaging.broker import Publisher
from ticketguard_common.messaging.consumer import Consumer
from ticketguard_common.messaging.sql import SqlOutboxRelay, SqlProcessor

from .db import background, background_sessions, engine
from .routers import profile
from .services.profile_service import on_user_registered
from .settings import settings
from .topology import QUEUE

MIGRATIONS = Path(__file__).parent / "migrations"

publisher = Publisher(settings.rabbitmq_url)

app = create_app(
    settings.service_name, log_level=settings.log_level,
    checks=[migration_check(engine, MIGRATIONS)],  # not the broker (SAD 4.3)
    tasks=[SqlOutboxRelay(settings.service_name, background_sessions, publisher,
                          interval_sec=settings.outbox_interval_sec).run,
           Consumer(settings.rabbitmq_url, QUEUE, SqlProcessor(QUEUE, background_sessions),
                    {"user.registered": on_user_registered}).run],
    on_shutdown=[publisher.close, engine.dispose, background.dispose])
install_db_error_handlers(app)
app.include_router(profile.router)
