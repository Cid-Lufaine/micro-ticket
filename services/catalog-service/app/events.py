"""Event administration (UC17, UC18) and the messages it publishes through the outbox (SAD 3.4).

DRAFT -> ON_SALE publishes event.published (with the seat layout) and event.status_changed in the same
transaction as the change. Later status changes publish event.status_changed only. Layout and prices
are frozen once published: reservation keeps the seats and prices it received.
"""
import uuid
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.errors import ProblemError, not_found
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

from .models import Event, EventZonePrice, Venue

PRODUCER = "catalog-service"
# Descriptive only (catalogue cards and filter): not part of event.published.
GENRES = ("rock", "pop", "electronic", "indie", "jazz", "acoustic", "classical", "latin", "other")
Genre = Literal["rock", "pop", "electronic", "indie", "jazz", "acoustic", "classical", "latin", "other"]
TRANSITIONS = {
    "DRAFT": {"ON_SALE", "CANCELLED"},
    "ON_SALE": {"PAUSED", "CANCELLED", "CLOSED"},
    "PAUSED": {"ON_SALE", "CANCELLED", "CLOSED"},
    "CANCELLED": set(),
    "CLOSED": set(),
}


class ZonePrice(BaseModel):
    zone_id: str = Field(min_length=1, max_length=64)
    amount_minor: int = Field(ge=0, le=10**10)
    currency: str = Field(default="MXN", pattern="^MXN$")


class EventCreate(BaseModel):
    venue_id: uuid.UUID
    title: str = Field(min_length=2, max_length=200)
    genre: Genre = "other"
    event_date: date
    starts_at: datetime
    sale_opens_at: datetime
    queue_opens_at: datetime | None = None
    cancellation_window_hours: int = Field(default=48, ge=0, le=24 * 365)
    prices: list[ZonePrice] = Field(default_factory=list, max_length=200)
    blocked_seats: list[str] = Field(default_factory=list, max_length=50_000)

    @model_validator(mode="after")
    def _dates(self):
        for value in (self.starts_at, self.sale_opens_at, self.queue_opens_at):
            if value is not None and value.tzinfo is None:
                raise ValueError("dates need a time zone")
        if self.sale_opens_at >= self.starts_at:
            raise ValueError("sale_opens_at must be before starts_at")
        if self.queue_opens_at is not None and self.queue_opens_at > self.sale_opens_at:
            raise ValueError("queue_opens_at cannot be after sale_opens_at")
        return self


class EventUpdate(BaseModel):
    status: str | None = None
    genre: Genre | None = None  # any time: it does not change what is sold
    sale_opens_at: datetime | None = None
    cancellation_window_hours: int | None = Field(default=None, ge=0, le=24 * 365)
    prices: list[ZonePrice] | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _dates(self):
        if self.sale_opens_at is not None and self.sale_opens_at.tzinfo is None:
            raise ValueError("dates need a time zone")
        return self


def iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def event_view(event: Event) -> dict:
    prices = {p.zone_id: p for p in event.prices}
    return {
        "id": str(event.id), "title": event.title, "status": event.status, "genre": event.genre,
        "venue": {"id": str(event.venue.id), "name": event.venue.name, "city_id": event.venue.city_id,
                  "city": event.venue.city.name, "venue_class": event.venue.venue_class,
                  "shape": event.venue.shape, "capacity": event.venue.capacity},
        "event_date": event.event_date.isoformat(), "starts_at": iso(event.starts_at),
        "sale_opens_at": iso(event.sale_opens_at),
        "queue_opens_at": iso(event.queue_opens_at) if event.queue_opens_at else None,
        "cancellation_window_hours": event.cancellation_window_hours,
        "zones": [{"zone_id": z.zone_id, "name": z.name, "seat_count": z.seat_count,
                   "price": ({"amount_minor": prices[z.zone_id].amount_minor,
                              "currency": prices[z.zone_id].currency} if z.zone_id in prices else None)}
                  for z in event.venue.zones],
    }


def published_data(event: Event) -> dict:
    """event.published data: the layout without coordinates and without blocked seats."""
    blocked = set(event.blocked_seats)
    prices = {p.zone_id: p.amount_minor for p in event.prices}
    zones = []
    for zone in event.venue.zones:
        rows = [{"row_id": r["row_id"],
                 "seats": [{"seat_id": s["seat_id"], "number": s["number"]}
                           for s in r["seats"] if s["seat_id"] not in blocked]}
                for r in zone.layout]
        rows = [r for r in rows if r["seats"]]
        if rows:
            zones.append({"zone_id": zone.zone_id, "name": zone.name,
                          "price": {"amount_minor": prices[zone.zone_id], "currency": "MXN"}, "rows": rows})
    data = {"event_id": str(event.id), "owner_id": str(event.owner_id), "venue_id": str(event.venue_id),
            "name": event.title, "venue_class": event.venue.venue_class,
            "sale_opens_at": iso(event.sale_opens_at), "starts_at": iso(event.starts_at), "zones": zones}
    if event.queue_opens_at is not None:
        data["queue_opens_at"] = iso(event.queue_opens_at)
    return data


def _message(kind: str, data: dict) -> Envelope:
    return Envelope(type=kind, producer=PRODUCER, data=data)


def _conflict(code: str, title: str, detail: str) -> ProblemError:
    return ProblemError(409, code, title, detail)


class EventService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self.sessions = sessions

    async def create(self, owner_id: str, body: EventCreate) -> dict:
        async with self.sessions() as session:
            venue = await session.get(Venue, body.venue_id)
            if venue is None:
                raise ProblemError(422, "venue_not_found", "Venue not found",
                                   f"Venue {body.venue_id} does not exist.")
            zones = {z.zone_id for z in venue.zones}
            unknown = {p.zone_id for p in body.prices} - zones
            if unknown:
                raise ProblemError(422, "zone_not_found", "Zone not found",
                                   f"Zones not in this venue: {', '.join(sorted(unknown))}.")
            seats = {s["seat_id"] for z in venue.zones for r in z.layout for s in r["seats"]}
            if set(body.blocked_seats) - seats:
                raise ProblemError(422, "seat_not_found", "Seat not found",
                                   "blocked_seats lists seats that are not in this venue.")
            event = Event(owner_id=uuid.UUID(owner_id), venue_id=venue.id, title=body.title, genre=body.genre,
                          event_date=body.event_date, starts_at=body.starts_at,
                          sale_opens_at=body.sale_opens_at, queue_opens_at=body.queue_opens_at,
                          cancellation_window_hours=body.cancellation_window_hours,
                          blocked_seats=sorted(set(body.blocked_seats)), status="DRAFT")
            event.prices = [EventZonePrice(zone_id=p.zone_id, venue_id=venue.id, amount_minor=p.amount_minor,
                                           currency=p.currency) for p in body.prices]
            session.add(event)
            try:
                await session.commit()
            except IntegrityError as exc:
                if "uq_venue_event_date" in str(exc.orig):
                    raise _conflict("venue_date_taken", "Venue already booked on this date",
                                    f"The venue already has an event on {body.event_date}.") from exc
                raise
            return event_view(await self._get(session, event.id))

    async def mine(self, owner_id: str) -> list[dict]:
        async with self.sessions() as session:
            events = (await session.scalars(
                select(Event).where(Event.owner_id == uuid.UUID(owner_id))
                .order_by(Event.starts_at, Event.id))).unique().all()
            return [event_view(e) for e in events]

    async def read(self, owner_id: str, event_id: uuid.UUID) -> dict:
        async with self.sessions() as session:
            return event_view(await self._owned(session, owner_id, event_id))

    async def update(self, owner_id: str, event_id: uuid.UUID, body: EventUpdate) -> dict:
        async with self.sessions() as session, session.begin():
            event = await self._owned(session, owner_id, event_id, lock=True)
            previous = event.status
            if body.prices is not None:
                if previous != "DRAFT":
                    raise _conflict("event_published", "Event already published",
                                    "Prices cannot change once the event is published.")
                zones = {z.zone_id for z in event.venue.zones}
                if {p.zone_id for p in body.prices} - zones:
                    raise ProblemError(422, "zone_not_found", "Zone not found",
                                       "A price refers to a zone that is not in this venue.")
                current = {p.zone_id: p for p in event.prices}
                for p in body.prices:
                    if p.zone_id in current:
                        current[p.zone_id].amount_minor = p.amount_minor
                    else:
                        event.prices.append(EventZonePrice(zone_id=p.zone_id, venue_id=event.venue_id,
                                                           amount_minor=p.amount_minor, currency=p.currency))
            if body.genre is not None:
                event.genre = body.genre
            if body.cancellation_window_hours is not None:
                event.cancellation_window_hours = body.cancellation_window_hours
            opens_changed = body.sale_opens_at is not None and body.sale_opens_at != event.sale_opens_at
            if body.sale_opens_at is not None:
                if body.sale_opens_at >= event.starts_at or (
                        event.queue_opens_at is not None and event.queue_opens_at > body.sale_opens_at):
                    raise ProblemError(422, "validation_error", "Invalid request",
                                       "sale_opens_at must be after queue_opens_at and before starts_at.")
                event.sale_opens_at = body.sale_opens_at
            status = body.status or previous
            if status != previous:
                if status not in TRANSITIONS.get(previous, set()):
                    raise _conflict("invalid_transition", "Invalid status change",
                                    f"An event cannot go from {previous} to {status}.")
                if previous == "DRAFT" and status == "ON_SALE":
                    missing = {z.zone_id for z in event.venue.zones} - {p.zone_id for p in event.prices}
                    if missing:
                        raise ProblemError(422, "price_missing", "Price missing",
                                           f"Set a price for every zone first: {', '.join(sorted(missing))}.")
                    await session.flush()
                    await add_to_outbox(session, _message("event.published", published_data(event)))
                event.status = status
            if status != "DRAFT" and (status != previous or opens_changed):
                await add_to_outbox(session, _message("event.status_changed", {
                    "event_id": str(event.id), "status": status, "sale_opens_at": iso(event.sale_opens_at)}))
            await session.flush()
            return event_view(event)

    # --- public reads -------------------------------------------------------------------
    async def listing(self, city: str | None, limit: int, cursor: tuple[datetime, uuid.UUID] | None,
                      genre: str | None = None) -> dict:
        async with self.sessions() as session:
            query = select(Event).join(Event.venue).where(Event.status != "DRAFT")
            if city:
                query = query.where(Venue.city_id == city)
            if genre:
                query = query.where(Event.genre == genre)
            if cursor:
                query = query.where((Event.starts_at, Event.id) > cursor)
            events = (await session.scalars(
                query.order_by(Event.starts_at, Event.id).limit(limit + 1))).unique().all()
            more = len(events) > limit
            events = events[:limit]
            return {"items": [event_view(e) for e in events],
                    "next_cursor": f"{iso(events[-1].starts_at)}_{events[-1].id}" if more else None}

    async def public(self, event_id: uuid.UUID) -> Event:
        """Drafts are not public: 404, like any other unknown event."""
        async with self.sessions() as session:
            event = await self._get(session, event_id)
            if event is None or event.status == "DRAFT":
                raise not_found("Event not found.")
            return event

    async def venues(self, city: str | None) -> list[Venue]:
        async with self.sessions() as session:
            query = select(Venue).order_by(Venue.city_id, Venue.capacity.desc(), Venue.name)
            if city:
                query = query.where(Venue.city_id == city)
            return list((await session.scalars(query)).unique().all())

    @staticmethod
    async def _get(session: AsyncSession, event_id: uuid.UUID, lock: bool = False) -> Event | None:
        query = select(Event).where(Event.id == event_id).execution_options(populate_existing=True)
        if lock:
            query = query.with_for_update(of=Event)
        return (await session.scalars(query)).unique().one_or_none()

    async def _owned(self, session, owner_id: str, event_id: uuid.UUID, lock: bool = False) -> Event:
        """Another manager's event answers 404, not 403."""
        event = await self._get(session, event_id, lock)
        if event is None or str(event.owner_id) != owner_id:
            raise not_found("Event not found.")
        return event
