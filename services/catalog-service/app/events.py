"""Event administration (UC16-UC19, SAD 3.2) and the messages it publishes through the outbox (SAD 3.4).

publish: DRAFT -> ON_SALE, publishes event.published (with the seat layout) and event.status_changed in the same
transaction. pause / resume / cancel publish event.status_changed. Prices change only in DRAFT or PAUSED (R14); on
a PAUSED event the change publishes event.prices_changed so reservation charges them from the resume on. CLOSED is
never requested: close_started() sets it when the event starts. The layout is frozen once published.
"""
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import joinedload, selectinload

from ticketguard_common.errors import ProblemError, not_found
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

from .layouts import outline
from .models import Event, EventZonePrice, Venue, Zone

PRODUCER = "catalog-service"
# Descriptive only (catalogue cards and filter): not part of event.published.
GENRES = ("rock", "pop", "electronic", "indie", "jazz", "acoustic", "classical", "latin", "other")
Genre = Literal["rock", "pop", "electronic", "indie", "jazz", "acoustic", "classical", "latin", "other"]
PAUSE_WINDOW = timedelta(hours=48)  # R14: no pausing within 48 h of the event

# Local time of the three cities (SAD 1.1). Mexico has had no daylight saving time since 2022.
VENUE_TIME = timezone(timedelta(hours=-6))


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
        if self.event_date != self.starts_at.astimezone(VENUE_TIME).date():  # R13 is checked on event_date
            raise ValueError("event_date must be the day of starts_at in the venue's local time (UTC-6)")
        return self


class EventUpdate(BaseModel):
    """Descriptive details only: status and prices have their own actions (SAD 3.2)."""
    model_config = ConfigDict(extra="forbid")  # an old client sending status or prices gets 422, not silence

    genre: Genre | None = None  # any time: it does not change what is sold
    sale_opens_at: datetime | None = None
    cancellation_window_hours: int | None = Field(default=None, ge=0, le=24 * 365)

    @model_validator(mode="after")
    def _dates(self):
        if self.sale_opens_at is not None and self.sale_opens_at.tzinfo is None:
            raise ValueError("dates need a time zone")
        return self


class PricesUpdate(BaseModel):
    prices: list[ZonePrice] = Field(min_length=1, max_length=200)


def iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


VENUE_LAYOUT = selectinload(Venue.zones).undefer(Zone.layout)
EVENT_LAYOUT = joinedload(Event.venue).selectinload(Venue.zones).undefer(Zone.layout)


def event_view(event: Event) -> dict:
    prices = {p.zone_id: p for p in event.prices}
    return {
        "id": str(event.id), "title": event.title, "status": event.status, "genre": event.genre,
        "venue": {"id": str(event.venue.id), "name": event.venue.name, "city_id": event.venue.city_id,
                  "city": event.venue.city.name, "venue_class": event.venue.venue_class,
                  "shape": event.venue.shape, "capacity": event.venue.capacity},
        "city_name": event.city_name or event.venue.city.name,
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
            "sale_opens_at": iso(event.sale_opens_at), "starts_at": iso(event.starts_at),
            "cancellation_window_hours": event.cancellation_window_hours, "zones": zones}
    if event.queue_opens_at is not None:
        data["queue_opens_at"] = iso(event.queue_opens_at)
    return data


def _message(kind: str, data: dict) -> Envelope:
    return Envelope(type=kind, producer=PRODUCER, data=data)


def _conflict(code: str, title: str, detail: str) -> ProblemError:
    return ProblemError(409, code, title, detail)


def _require(event: Event, *statuses: str) -> None:
    if event.status not in statuses:
        raise _conflict("invalid_transition", "Invalid status change",
                        f"Not possible while the event is {event.status}.")


def _not_started(event: Event) -> None:
    """R16: an event that has started is never put on sale."""
    if event.starts_at <= datetime.now(UTC):
        raise _conflict("invalid_transition", "Event already started",
                        "The event has already started: its tickets can no longer be sold.")


def _status_message(event: Event) -> Envelope:
    return _message("event.status_changed", {"event_id": str(event.id), "status": event.status,
                                             "sale_opens_at": iso(event.sale_opens_at)})


class EventService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self.sessions = sessions
        self._sections: dict[uuid.UUID, dict[str, dict]] = {}

    async def create(self, owner_id: str, body: EventCreate) -> dict:
        if body.starts_at <= datetime.now(UTC):  # R16
            raise ProblemError(422, "validation_error", "Invalid request", "starts_at must be in the future.")
        async with self.sessions() as session:
            venue = await session.get(Venue, body.venue_id, options=[VENUE_LAYOUT])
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
                          blocked_seats=sorted(set(body.blocked_seats)), city_name=venue.city.name,
                          status="DRAFT")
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

    async def mine(self, owner_id: str, limit: int, cursor: tuple[datetime, uuid.UUID] | None) -> dict:
        async with self.sessions() as session:
            return await self._page(session, select(Event).where(Event.owner_id == uuid.UUID(owner_id)),
                                    limit, cursor)

    async def read(self, owner_id: str, event_id: uuid.UUID) -> dict:
        async with self.sessions() as session:
            return event_view(await self._owned(session, owner_id, event_id))

    async def update(self, owner_id: str, event_id: uuid.UUID, body: EventUpdate) -> dict:
        async with self.sessions() as session, session.begin():
            event = await self._owned(session, owner_id, event_id, lock=True)
            if event.status in ("CANCELLED", "CLOSED"):
                raise _conflict("invalid_transition", "Event ended", f"The event is {event.status}.")
            if body.genre is not None:
                event.genre = body.genre
            if body.cancellation_window_hours not in (None, event.cancellation_window_hours):
                if event.status != "DRAFT":  # buyers were sold tickets under the published window
                    raise _conflict("invalid_transition", "Window fixed",
                                    "cancellation_window_hours changes only while the event is DRAFT.")
                event.cancellation_window_hours = body.cancellation_window_hours
            if body.sale_opens_at is not None and body.sale_opens_at != event.sale_opens_at:
                if body.sale_opens_at >= event.starts_at or (
                        event.queue_opens_at is not None and event.queue_opens_at > body.sale_opens_at):
                    raise ProblemError(422, "validation_error", "Invalid request",
                                       "sale_opens_at must be after queue_opens_at and before starts_at.")
                event.sale_opens_at = body.sale_opens_at
                if event.status != "DRAFT":
                    await add_to_outbox(session, _status_message(event))
            await session.flush()
            return event_view(event)

    async def publish(self, owner_id: str, event_id: uuid.UUID) -> dict:
        async with self.sessions() as session, session.begin():
            event = await self._owned(session, owner_id, event_id, lock=True, layout=True)
            _require(event, "DRAFT")
            _not_started(event)
            missing = {z.zone_id for z in event.venue.zones} - {p.zone_id for p in event.prices}
            if missing:
                raise ProblemError(422, "price_missing", "Price missing",
                                   f"Set a price for every zone first: {', '.join(sorted(missing))}.")
            event.status = "ON_SALE"
            await session.flush()
            await add_to_outbox(session, _message("event.published", published_data(event)))
            await add_to_outbox(session, _status_message(event))
            return event_view(event)

    async def change_prices(self, owner_id: str, event_id: uuid.UUID, body: PricesUpdate) -> dict:
        async with self.sessions() as session, session.begin():
            event = await self._owned(session, owner_id, event_id, lock=True)
            if event.status not in ("DRAFT", "PAUSED"):
                raise _conflict("prices_locked", "Prices locked",
                                "Prices change only while the event is DRAFT or PAUSED (R14).")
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
            await session.flush()
            if event.status == "PAUSED":  # published: reservation must charge the new prices
                await add_to_outbox(session, _message("event.prices_changed", {
                    "event_id": str(event.id), "changed_at": iso(datetime.now(UTC)),
                    "zones": [{"zone_id": p.zone_id, "price": {"amount_minor": p.amount_minor,
                                                               "currency": p.currency}}
                              for p in sorted(event.prices, key=lambda p: p.zone_id)]}))
            return event_view(event)

    async def pause(self, owner_id: str, event_id: uuid.UUID) -> dict:
        async with self.sessions() as session, session.begin():
            event = await self._owned(session, owner_id, event_id, lock=True)
            _require(event, "ON_SALE")
            if event.starts_at - datetime.now(UTC) < PAUSE_WINDOW:
                raise _conflict("pause_window_closed", "Too late to pause",
                                "A sale cannot be paused within 48 hours of the event (R14).")
            return await self._move(session, event, "PAUSED")

    async def resume(self, owner_id: str, event_id: uuid.UUID) -> dict:
        async with self.sessions() as session, session.begin():
            event = await self._owned(session, owner_id, event_id, lock=True)
            _require(event, "PAUSED")
            _not_started(event)
            return await self._move(session, event, "ON_SALE")

    async def cancel(self, owner_id: str, event_id: uuid.UUID) -> dict:
        """R15. Repeating it answers the cancelled event again. A DRAFT was never published: no message."""
        async with self.sessions() as session, session.begin():
            event = await self._owned(session, owner_id, event_id, lock=True)
            if event.status == "CANCELLED":
                return event_view(event)
            _require(event, "DRAFT", "ON_SALE", "PAUSED")
            if event.status == "DRAFT":
                event.status = "CANCELLED"
                await session.flush()
                return event_view(event)
            return await self._move(session, event, "CANCELLED")

    async def close_started(self, now: datetime | None = None, batch: int = 100) -> int:
        """ON_SALE or PAUSED events that have started become CLOSED (SAD 2.3: automatic). SKIP LOCKED lets
        both replicas run it; an event being changed by its manager is closed on the next pass."""
        async with self.sessions() as session, session.begin():
            due = (await session.scalars(
                select(Event).where(Event.status.in_(("ON_SALE", "PAUSED")),
                                    Event.starts_at <= (now or datetime.now(UTC)))
                .order_by(Event.starts_at).limit(batch)
                .with_for_update(skip_locked=True, of=Event))).unique().all()
            for event in due:
                await self._move(session, event, "CLOSED")
            return len(due)

    @staticmethod
    async def _move(session: AsyncSession, event: Event, status: str) -> dict:
        event.status = status
        await session.flush()
        await add_to_outbox(session, _status_message(event))
        return event_view(event)

    # --- public reads -------------------------------------------------------------------
    async def listing(self, city: str | None, limit: int, cursor: tuple[datetime, uuid.UUID] | None,
                      genre: str | None = None, venue_class: str | None = None,
                      first: date | None = None, last: date | None = None, shape: str | None = None) -> dict:
        async with self.sessions() as session:
            query = select(Event).join(Event.venue).where(Event.status != "DRAFT")
            if city:
                query = query.where(Venue.city_id == city)
            if genre:
                query = query.where(Event.genre == genre)
            if venue_class:
                query = query.where(Venue.venue_class == venue_class)
            if shape:
                query = query.where(Venue.shape == shape)
            if first:
                query = query.where(Event.event_date >= first)
            if last:
                query = query.where(Event.event_date <= last)
            return await self._page(session, query, limit, cursor)

    @staticmethod
    async def _page(session: AsyncSession, query, limit: int,
                    cursor: tuple[datetime, uuid.UUID] | None) -> dict:
        """Keyset page by (starts_at, id). The cursor keeps the microseconds: rounded, it would repeat events."""
        if cursor:
            query = query.where(tuple_(Event.starts_at, Event.id) > cursor)
        events = (await session.scalars(
            query.order_by(Event.starts_at, Event.id).limit(limit + 1))).unique().all()
        more = len(events) > limit
        events = events[:limit]
        last = events[-1].starts_at.astimezone(UTC).isoformat().replace("+00:00", "Z") if more else None
        return {"items": [event_view(e) for e in events],
                "next_cursor": f"{last}_{events[-1].id}" if more else None}

    async def public(self, event_id: uuid.UUID, layout: bool = False) -> Event:
        """Drafts are not public: 404, like any other unknown event."""
        async with self.sessions() as session:
            event = await self._get(session, event_id, layout=layout)
            if event is None or event.status == "DRAFT":
                raise not_found("Event not found.")
            return event

    async def sections(self, event_id: uuid.UUID) -> dict[str, dict]:
        """zone_id -> outline and seats on sale. Reading them needs the whole layout, which does not change once the
        event is published: it is read once per event and instance."""
        if event_id not in self._sections:
            event = await self.public(event_id, layout=True)
            blocked = set(event.blocked_seats)
            if len(self._sections) >= 1000:
                self._sections.clear()
            self._sections[event_id] = {z.zone_id: {
                "outline": outline(z.layout),
                "on_sale": sum(s["seat_id"] not in blocked for r in z.layout for s in r["seats"])}
                for z in event.venue.zones}
        return self._sections[event_id]

    async def zone_layout(self, venue_id: uuid.UUID, zone_id: str) -> list:
        async with self.sessions() as session:
            return (await session.execute(select(Zone.layout).where(
                Zone.venue_id == venue_id, Zone.zone_id == zone_id))).scalar_one()

    async def venue(self, venue_id: uuid.UUID) -> Venue | None:
        """One venue with its layout. Only that one: together they are too large to load (75,000 seats)."""
        async with self.sessions() as session:
            return await session.scalar(select(Venue).where(Venue.id == venue_id).options(VENUE_LAYOUT))

    async def venues(self, city: str | None) -> list[Venue]:
        async with self.sessions() as session:
            query = select(Venue).order_by(Venue.city_id, Venue.capacity.desc(), Venue.name)
            if city:
                query = query.where(Venue.city_id == city)
            return list((await session.scalars(query)).unique().all())

    @staticmethod
    async def _get(session: AsyncSession, event_id: uuid.UUID, lock: bool = False,
                   layout: bool = False) -> Event | None:
        query = select(Event).where(Event.id == event_id).execution_options(populate_existing=True)
        if lock:
            query = query.with_for_update(of=Event)
        if layout:
            query = query.options(EVENT_LAYOUT)
        return (await session.scalars(query)).unique().one_or_none()

    async def _owned(self, session, owner_id: str, event_id: uuid.UUID, lock: bool = False,
                     layout: bool = False) -> Event:
        """Another manager's event answers 404, not 403."""
        event = await self._get(session, event_id, lock, layout)
        if event is None or str(event.owner_id) != owner_id:
            raise not_found("Event not found.")
        return event
