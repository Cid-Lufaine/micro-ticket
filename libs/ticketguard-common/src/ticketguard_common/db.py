"""PostgreSQL: motor con los límites del SAD 4.4, readiness y migraciones."""
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from sqlalchemy import MetaData, create_engine, pool, text
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from .errors import problem_response, service_unavailable


def make_engine(url: str, *, pool_size: int = 20, pre_ping: bool = True) -> AsyncEngine:
    """pre_ping=False saves a round trip per transaction. After a database restart, the first request that finds a
    dead connection answers 503 and SQLAlchemy discards the whole pool."""
    return create_async_engine(
        url, pool_size=pool_size, max_overflow=0, pool_timeout=2, pool_pre_ping=pre_ping, pool_recycle=1800,
        connect_args={"options": "-c statement_timeout=2000 -c lock_timeout=500",
                      "connect_timeout": 2})


def make_sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


def install_db_error_handlers(app: FastAPI) -> None:
    """lock/statement timeout, pool agotado o base caída → 503 con Retry-After."""

    async def unavailable(_, exc):
        return problem_response(service_unavailable(retry_after=1))

    app.add_exception_handler(OperationalError, unavailable)
    app.add_exception_handler(PoolTimeout, unavailable)


def _config(migrations: Path, url: str = "") -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(migrations))
    cfg.attributes["url"] = url
    return cfg


def migration_check(engine: AsyncEngine, migrations: Path):
    """Readiness: base accesible y migrada hasta la última revisión de la imagen."""
    head = ScriptDirectory.from_config(_config(migrations)).get_current_head()

    async def check() -> None:
        async with engine.connect() as conn:
            found = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        if found != head:
            raise RuntimeError(f"migración {found}, se esperaba {head}")

    return check


def upgrade(migrations: Path, url: str) -> None:
    command.upgrade(_config(migrations, url), "head")


def run_env(metadata: MetaData) -> None:
    """Cuerpo de migrations/env.py de cada servicio."""
    from alembic import context

    engine = create_engine(context.config.attributes["url"], poolclass=pool.NullPool)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=metadata)
        with context.begin_transaction():
            # Serializa migraciones concurrentes.
            conn.execute(text("SELECT pg_advisory_xact_lock(727461)"))
            context.run_migrations()
        conn.commit()
