"""Transactional outbox and processed_messages on PostgreSQL."""
from collections.abc import Awaitable, Callable

from sqlalchemy import (BigInteger, Column, DateTime, Identity, Index, MetaData, String, Table, Uuid,
                        func, insert, select, update)
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .broker import Publisher
from .envelope import Envelope
from .relay import BaseRelay

SqlHandler = Callable[[AsyncSession, Envelope], Awaitable[None]]


def outbox_table(metadata: MetaData) -> Table:
    table = Table(
        "outbox", metadata,
        Column("id", BigInteger, Identity(always=True), primary_key=True),
        Column("event_id", Uuid, nullable=False, unique=True),
        Column("type", String(100), nullable=False),
        Column("envelope", JSONB, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("published_at", DateTime(timezone=True)))
    Index("ix_outbox_pending", table.c.id, postgresql_where=table.c.published_at.is_(None))
    return table


def processed_messages_table(metadata: MetaData) -> Table:
    return Table(
        "processed_messages", metadata,
        Column("consumer", String(100), primary_key=True),
        Column("event_id", Uuid, primary_key=True),
        Column("type", String(100), nullable=False),
        Column("processed_at", DateTime(timezone=True), nullable=False, server_default=func.now()))


# Internal views, independent of the metadata of the service.
_meta = MetaData()
OUTBOX, PROCESSED = outbox_table(_meta), processed_messages_table(_meta)


async def add_to_outbox(session: AsyncSession, envelope: Envelope) -> None:
    """Call it inside the same transaction as the state change."""
    await session.execute(insert(OUTBOX).values(
        event_id=envelope.event_id, type=envelope.type, envelope=envelope.model_dump(mode="json")))


class SqlOutboxRelay(BaseRelay):
    """SKIP LOCKED allows several instances. A crash between publishing and marking duplicates: that is valid."""

    def __init__(self, service: str, sessions: async_sessionmaker[AsyncSession],
                 publisher: Publisher, **kwargs):
        super().__init__(service, publisher, **kwargs)
        self.sessions = sessions

    async def flush(self) -> int:
        await self.publisher.ensure()  # no transaction is opened without a broker
        async with self.sessions.begin() as session:
            rows = (await session.execute(
                select(OUTBOX.c.id, OUTBOX.c.envelope).where(OUTBOX.c.published_at.is_(None))
                .order_by(OUTBOX.c.id).limit(self.batch).with_for_update(skip_locked=True))).all()
            if rows:
                await self.publisher.publish([Envelope.model_validate(r.envelope) for r in rows])
                await session.execute(update(OUTBOX).where(OUTBOX.c.id.in_([r.id for r in rows]))
                                      .values(published_at=func.now()))
        return len(rows)

    async def lag_seconds(self) -> float:
        async with self.sessions() as session:
            lag = (await session.execute(
                select(func.extract("epoch", func.now() - func.min(OUTBOX.c.created_at)))
                .where(OUTBOX.c.published_at.is_(None)))).scalar()
        return float(lag or 0)


class SqlProcessor:
    """Records event_id and runs the handler in ONE transaction."""

    def __init__(self, consumer: str, sessions: async_sessionmaker[AsyncSession]):
        self.consumer, self.sessions = consumer, sessions

    async def process(self, envelope: Envelope, handler: SqlHandler) -> bool:
        async with self.sessions.begin() as session:
            inserted = (await session.execute(
                pg_insert(PROCESSED).values(consumer=self.consumer, event_id=envelope.event_id,
                                            type=envelope.type)
                .on_conflict_do_nothing().returning(PROCESSED.c.event_id))).first()
            if inserted is None:
                return False
            await handler(session, envelope)
        return True
