"""reservation-service: inventory, hold, checkout, confirmation and reconciliation.

The same image runs as API (ROLE=api) and as reservation-worker (ROLE=worker): one Python process has one core, and
the loops took it from the requests (docs/resultados-fase-5.md, section 5).
"""
from pathlib import Path

from ticketguard_common.app import create_app
from ticketguard_common.db import (install_db_error_handlers, make_engine, make_sessions,
                                   migration_check)
from ticketguard_common.messaging.broker import Publisher
from ticketguard_common.messaging.consumer import Consumer
from ticketguard_common.messaging.sql import SqlOutboxRelay, SqlProcessor

from .api import install_api
from .availability import AvailabilityPublisher
from .breaker import Breaker
from .checkout import CheckoutService
from .handlers import make_handlers
from .beneficiaries import BeneficiaryService
from .holds import HoldService
from .sales import SalesService
from .seatmap import SeatMapService
from .payments import PaymentClient
from .reconciler import Reconciler
from .settings import Settings
from .sweeper import Sweeper
from .tickets import TicketService
from .topology import QUEUE

MIGRATIONS = Path(__file__).parent / "migrations"

settings = Settings()
# Separate connections: a peak of requests does not stop the sweeper nor the relay.
engine = make_engine(settings.database_url, pool_size=settings.db_pool_api, pre_ping=False)
background = make_engine(settings.database_url, pool_size=settings.db_pool_background)
sessions, background_sessions = make_sessions(engine), make_sessions(background)
publisher = Publisher(settings.rabbitmq_url)
payments = PaymentClient(settings)
breaker = Breaker(settings.breaker_failures, settings.breaker_window_sec,
                  settings.breaker_open_sec)
reconciler = Reconciler(background_sessions, payments, settings)

tasks = [
    Sweeper(background_sessions, settings).run,
    AvailabilityPublisher(background_sessions, settings).run,
    reconciler.run_checks, reconciler.run_expiry, reconciler.run_refunds,
    SqlOutboxRelay(settings.service_name, background_sessions, publisher,
                   interval_sec=settings.outbox_interval_sec).run,
    Consumer(settings.rabbitmq_url, QUEUE, SqlProcessor(QUEUE, background_sessions),
             make_handlers(settings.max_failed_attempts)).run]

app = create_app(
    settings.service_name, log_level=settings.log_level,
    checks=[migration_check(engine, MIGRATIONS)],  # does not depend on the broker (SAD 4.3)
    tasks=[] if settings.role == "api" else tasks,
    on_shutdown=[publisher.close, payments.close, engine.dispose, background.dispose])
install_db_error_handlers(app)
if settings.role != "worker":
    install_api(app, HoldService(sessions, settings),
                CheckoutService(sessions, payments, breaker, settings), TicketService(sessions),
                SeatMapService(sessions, settings.seat_map_cache_sec), BeneficiaryService(sessions),
                SalesService(sessions))
