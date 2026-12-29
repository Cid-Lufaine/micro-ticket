"""Catalog data (SAD 2.2): cities, venues and their seat layout, events and prices per zone."""
import uuid
from datetime import date, datetime

from sqlalchemy import (BigInteger, Date, DateTime, ForeignKey, ForeignKeyConstraint, Integer, String,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from ticketguard_common.messaging.sql import outbox_table, processed_messages_table


class Base(DeclarativeBase):
    pass


outbox = outbox_table(Base.metadata)
processed_messages = processed_messages_table(Base.metadata)


class City(Base):
    __tablename__ = "cities"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # e.g. "CDMX"
    name: Mapped[str] = mapped_column(String(100))
    country: Mapped[str] = mapped_column(String(2), default="MX")


class Venue(Base):
    __tablename__ = "venues"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    city_id: Mapped[str] = mapped_column(ForeignKey("cities.id"))
    name: Mapped[str] = mapped_column(String(150))
    venue_class: Mapped[str] = mapped_column(String(1))  # A large / B medium / C small (SAD 1.1)
    shape: Mapped[str] = mapped_column(String(20))  # theater | auditorium | stadium | grand_stadium (app/layouts.py)
    capacity: Mapped[int] = mapped_column(Integer)  # seats in the layout
    plan: Mapped[dict] = mapped_column(JSONB)  # stage, field and focus point, for drawing

    city: Mapped[City] = relationship(lazy="joined")
    zones: Mapped[list["Zone"]] = relationship(order_by="Zone.position", lazy="selectin")


class Zone(Base):
    __tablename__ = "zones"

    venue_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("venues.id"), primary_key=True)
    zone_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer)
    seat_count: Mapped[int] = mapped_column(Integer)
    default_price_minor: Mapped[int] = mapped_column(BigInteger)
    # [{row_id, seats: [{seat_id, number, x, y}]}]
    # Thousands of seats: read only by whoever asks for it (undefer), because decoding it in every catalogue query
    # took most of the service's CPU.
    layout: Mapped[list] = mapped_column(JSONB, deferred=True, deferred_raiseload=True)


class Event(Base):
    __tablename__ = "events"
    # R13: one show per venue and day.
    __table_args__ = (UniqueConstraint("venue_id", "event_date", name="uq_venue_event_date"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID]  # manager who created it; only they administer it
    venue_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("venues.id"))
    title: Mapped[str] = mapped_column(String(200))
    event_date: Mapped[date] = mapped_column(Date)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sale_opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    queue_opens_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # DRAFT -> ON_SALE <-> PAUSED; DRAFT/ON_SALE/PAUSED -> CANCELLED; ON_SALE/PAUSED -> CLOSED
    status: Mapped[str] = mapped_column(String(20), default="DRAFT")
    genre: Mapped[str] = mapped_column(String(20), default="other")  # see events.GENRES
    cancellation_window_hours: Mapped[int] = mapped_column(Integer, default=48)  # R12
    city_name: Mapped[str | None] = mapped_column(String(80))  # since 1.1.0; NULL if 1.0.0 created the event
    # Seats kept off sale (production, cameras, sold elsewhere): never published to reservation.
    blocked_seats: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    venue: Mapped[Venue] = relationship(lazy="joined")
    prices: Mapped[list["EventZonePrice"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class EventZonePrice(Base):
    __tablename__ = "event_zone_prices"
    __table_args__ = (ForeignKeyConstraint(["venue_id", "zone_id"], ["zones.venue_id", "zones.zone_id"]),)

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id"), primary_key=True)
    zone_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    venue_id: Mapped[uuid.UUID]
    amount_minor: Mapped[int] = mapped_column(BigInteger)  # minor units (SAD 3.1)
    currency: Mapped[str] = mapped_column(String(3), default="MXN")
