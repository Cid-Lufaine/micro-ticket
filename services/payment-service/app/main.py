"""payment-service: idempotent simulated charge, query and refund."""
from pathlib import Path

from ticketguard_common.app import create_app
from ticketguard_common.db import (install_db_error_handlers, make_engine, make_sessions,
                                   migration_check)
from ticketguard_common.messaging.broker import Publisher
from ticketguard_common.messaging.consumer import Consumer
from ticketguard_common.messaging.sql import SqlOutboxRelay, SqlProcessor

from .api import install_api
from .payments import PaymentService
from .psp import Psp
from .settings import Settings
from .topology import QUEUE

MIGRATIONS = Path(__file__).parent / "migrations"

settings = Settings()
# Separate connections: a peak of charges does not stop the relay nor the resolution.
engine = make_engine(settings.database_url, pool_size=settings.db_pool_api)
background = make_engine(settings.database_url, pool_size=settings.db_pool_background)
background_sessions = make_sessions(background)
publisher = Publisher(settings.rabbitmq_url)
psp = Psp(settings.psp_url, settings.psp_timeout_sec)
background_payments = PaymentService(background_sessions, psp, settings)

app = create_app(
    settings.service_name, log_level=settings.log_level,
    checks=[migration_check(engine, MIGRATIONS)],
    tasks=[background_payments.run_resolver,
           SqlOutboxRelay(settings.service_name, background_sessions, publisher,
                          interval_sec=settings.outbox_interval_sec).run,
           Consumer(settings.rabbitmq_url, QUEUE,
                    SqlProcessor(QUEUE, background_sessions),
                    {"ticket.cancelled": background_payments.on_ticket_cancelled}).run],
    on_shutdown=[publisher.close, psp.close, engine.dispose, background.dispose])
install_db_error_handlers(app)
install_api(app, PaymentService(make_sessions(engine), psp, settings),
            settings.service_token_secret)
