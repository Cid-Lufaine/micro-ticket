"""Engines and sessions: the API pool and a separate one for the relay and the consumer."""
from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from ticketguard_common.db import make_engine, make_sessions

from .settings import settings

engine = make_engine(settings.database_url, pool_size=settings.db_pool_api)
background = make_engine(settings.database_url, pool_size=settings.db_pool_background)
AsyncSessionLocal, background_sessions = make_sessions(engine), make_sessions(background)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with AsyncSessionLocal() as session:
        yield session
