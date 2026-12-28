"""payment-service: cobro simulado idempotente, consulta y reembolso."""
from pathlib import Path

from ticketguard_common.app import create_app
from ticketguard_common.db import (install_db_error_handlers, make_engine, make_sessions,
                                   migration_check)
from ticketguard_common.messaging.broker import Publisher
from ticketguard_common.messaging.sql import SqlOutboxRelay

from .api import install_api
from .payments import PaymentService
from .psp import Psp
from .settings import Settings

MIGRATIONS = Path(__file__).parent / "migrations"

settings = Settings()
# Conexiones separadas: un pico de cobros no detiene el relay ni la resolución.
engine = make_engine(settings.database_url, pool_size=settings.db_pool_api)
background = make_engine(settings.database_url, pool_size=settings.db_pool_background)
background_sessions = make_sessions(background)
publisher = Publisher(settings.rabbitmq_url)
psp = Psp(settings.psp_url, settings.psp_timeout_sec)

app = create_app(
    settings.service_name, log_level=settings.log_level,
    checks=[migration_check(engine, MIGRATIONS)],
    tasks=[PaymentService(background_sessions, psp, settings).run_resolver,
           SqlOutboxRelay(settings.service_name, background_sessions, publisher,
                          interval_sec=settings.outbox_interval_sec).run],
    on_shutdown=[publisher.close, psp.close, engine.dispose, background.dispose])
install_db_error_handlers(app)
install_api(app, PaymentService(make_sessions(engine), psp, settings),
            settings.service_token_secret)
