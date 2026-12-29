"""auth-service: accounts, credentials, tokens and password recovery (UC03–UC05)."""
from pathlib import Path

from ticketguard_common.app import create_app
from ticketguard_common.db import (install_db_error_handlers, make_engine, make_sessions,
                                   migration_check)
from ticketguard_common.messaging.broker import Publisher
from ticketguard_common.messaging.sql import SqlOutboxRelay

from .accounts import AccountService
from .api import install_api
from .passwords import Passwords
from .settings import Settings
from .tokens import Signer

MIGRATIONS = Path(__file__).parent / "migrations"

settings = Settings()
engine = make_engine(settings.database_url, pool_size=settings.db_pool_api)
background = make_engine(settings.database_url, pool_size=settings.db_pool_background)
sessions, background_sessions = make_sessions(engine), make_sessions(background)
publisher = Publisher(settings.rabbitmq_url)
signer = Signer(sessions, settings)
accounts = AccountService(sessions, signer, Passwords(settings), settings)

app = create_app(
    settings.service_name, log_level=settings.log_level,
    checks=[migration_check(engine, MIGRATIONS)],  # does not depend on the broker (SAD 4.3)
    tasks=[accounts.run_cleanup,
           SqlOutboxRelay(settings.service_name, background_sessions, publisher,
                          interval_sec=settings.outbox_interval_sec).run],
    on_shutdown=[publisher.close, engine.dispose, background.dispose])
install_db_error_handlers(app)
install_api(app, accounts, signer, settings.service_token_secret)
