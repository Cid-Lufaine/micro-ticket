"""PostgreSQL: engine with the limits of SAD 4.4, readiness and migrations."""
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
    """lock/statement timeout, exhausted pool or database down → 503 with Retry-After."""

    async def unavailable(_, exc):
        return problem_response(service_unavailable(retry_after=1))

    app.add_exception_handler(OperationalError, unavailable)
    app.add_exception_handler(PoolTimeout, unavailable)


def _config(migrations: Path, url: str = "") -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(migrations))
    cfg.attributes["url"] = url
    return cfg


def _revisions(migrations: Path) -> tuple[str | None, set[str]]:
    scripts = ScriptDirectory.from_config(_config(migrations))
    return scripts.get_current_head(), {r.revision for r in scripts.walk_revisions()}


def migration_check(engine: AsyncEngine, migrations: Path):
    """Readiness: database reachable and migrated at least up to the last revision of this image. A revision that
    the image does not know is a newer one: migrations only add (SAD 4.7), so the previous version keeps serving
    during an update and after a rollback."""
    head, known = _revisions(migrations)

    async def check() -> None:
        async with engine.connect() as conn:
            found = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        if found is None or (found in known and found != head):
            raise RuntimeError(f"migration {found}, expected {head}")

    return check


def upgrade(migrations: Path, url: str) -> None:
    """Up to the last revision of the image; nothing if a newer version already migrated the database (rollback)."""
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as conn:
        exists = conn.execute(text("SELECT to_regclass('alembic_version')")).scalar()
        found = conn.execute(text("SELECT version_num FROM alembic_version")).scalar() if exists else None
    engine.dispose()
    if found is None or found in _revisions(migrations)[1]:
        command.upgrade(_config(migrations, url), "head")


def run_env(metadata: MetaData) -> None:
    """Body of migrations/env.py in every service."""
    from alembic import context

    engine = create_engine(context.config.attributes["url"], poolclass=pool.NullPool)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=metadata)
        with context.begin_transaction():
            # Serialises concurrent migrations.
            conn.execute(text("SELECT pg_advisory_xact_lock(727461)"))
            context.run_migrations()
        conn.commit()
