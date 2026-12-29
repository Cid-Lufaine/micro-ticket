"""Public catalogue (UC01, UC02) and manager administration (UC17, UC18)."""
import json
import time
import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.auth import CurrentUser, User
from ticketguard_common.errors import ProblemError, not_found

from .availability import AvailabilityCache, is_stale
from .events import EventCreate, EventService, EventUpdate, Genre, PricesUpdate, event_view
from .models import City

BROWSE_CACHE = "public, max-age=5"  # listings: availability may be up to 5 s old (SAD 2.2)
PLAN_CACHE = "public, max-age=300"  # the layout of a published event does not change


def manager(user: CurrentUser) -> User:
    if user.role not in ("artist", "manager"):
        raise ProblemError(403, "forbidden", "Artist or manager role required",
                           "Only artists or managers can offer or administer events.")
    return user


Manager = Annotated[User, Depends(manager)]


def _cursor(value: str | None) -> tuple[datetime, uuid.UUID] | None:
    if not value:
        return None
    try:
        starts, _, event_id = value.partition("_")
        at = datetime.fromisoformat(starts)
        if at.tzinfo is None:
            raise ValueError("no time zone")
        return at, uuid.UUID(event_id)
    except ValueError as exc:
        raise ProblemError(400, "invalid_cursor", "Invalid cursor") from exc


def layout_response(body: dict, cache: str) -> JSONResponse:
    """A layout has up to 20,000 seats and is already plain JSON: FastAPI's own conversion would walk it seat by seat."""
    return JSONResponse(body, headers={"Cache-Control": cache})


def install_api(app: FastAPI, sessions: async_sessionmaker[AsyncSession], events: EventService,
                cache: AvailabilityCache, stale_sec: float = 30, memory_sec: float = 0) -> None:
    public = APIRouter(prefix="/v1")
    recent: dict[uuid.UUID, tuple[float, bytes]] = {}  # last availability answers of this instance

    @public.get("/cities")
    async def cities(response: Response):
        async with sessions() as session:
            rows = (await session.scalars(select(City).order_by(City.name))).all()
        response.headers["Cache-Control"] = PLAN_CACHE
        return {"items": [{"id": c.id, "name": c.name, "country": c.country} for c in rows]}

    @public.get("/venues")
    async def venues(response: Response, city: str | None = Query(default=None, max_length=32)):
        response.headers["Cache-Control"] = PLAN_CACHE
        return {"items": [{
            "id": str(v.id), "name": v.name, "city_id": v.city_id, "venue_class": v.venue_class,
            "shape": v.shape, "capacity": v.capacity,
            "zones": [{"zone_id": z.zone_id, "name": z.name, "seat_count": z.seat_count,
                       "default_price_minor": z.default_price_minor} for z in v.zones]}
            for v in await events.venues(city)]}

    @public.get("/venues/{venue_id}/plan")
    async def venue_plan(venue_id: uuid.UUID):
        """The venue layout with coordinates; managers use it to choose blocked seats before publishing."""
        venue = await events.venue(venue_id)
        if venue is None:
            raise not_found("Venue not found.")
        return layout_response({
            "venue_id": str(venue.id), "plan": venue.plan,
            "zones": [{"zone_id": z.zone_id, "name": z.name, "default_price_minor": z.default_price_minor,
                       "rows": z.layout} for z in venue.zones]}, PLAN_CACHE)

    @public.get("/events")
    async def list_events(response: Response, city: str | None = Query(default=None, max_length=32),
                          genre: Genre | None = None,
                          venue_class: Literal["A", "B", "C"] | None = None,
                          shape: Literal["theater", "auditorium", "stadium", "grand_stadium"] | None = None,
                          first: Annotated[date | None, Query(alias="from")] = None,
                          last: Annotated[date | None, Query(alias="to")] = None,
                          limit: int = Query(default=20, ge=1, le=100),
                          cursor: str | None = Query(default=None, max_length=100)):
        response.headers["Cache-Control"] = BROWSE_CACHE
        return await events.listing(city, limit, _cursor(cursor), genre, venue_class, first, last, shape)

    @public.get("/events/{event_id}")
    async def get_event(event_id: uuid.UUID, response: Response):
        response.headers["Cache-Control"] = BROWSE_CACHE
        return event_view(await events.public(event_id))

    @public.get("/events/{event_id}/plan")
    async def plan(event_id: uuid.UUID, view: Literal["full", "sections"] = "full"):
        """The whole seat layout with coordinates, to draw the map. Seat states come from reservation.
        It carries prices, which change while PAUSED (R14): cached no longer than the event itself."""
        event = await events.public(event_id, layout=view == "full")
        prices = {p.zone_id: p.amount_minor for p in event.prices}
        if view == "sections":  # what the map needs before a zone is chosen: 1 % of the size in the largest venue
            sections = await events.sections(event_id)
            return layout_response({
                "event_id": str(event.id), "plan": event.venue.plan,
                "zones": [{"zone_id": z.zone_id, "name": z.name, "seat_count": z.seat_count,
                           "price": {"amount_minor": prices.get(z.zone_id), "currency": "MXN"},
                           **sections[z.zone_id]} for z in event.venue.zones]}, BROWSE_CACHE)
        return layout_response({
            "event_id": str(event.id), "plan": event.venue.plan, "blocked_seats": event.blocked_seats,
            "zones": [{"zone_id": z.zone_id, "name": z.name,
                       "price": {"amount_minor": prices.get(z.zone_id), "currency": "MXN"},
                       "rows": z.layout} for z in event.venue.zones]}, BROWSE_CACHE)

    @public.get("/events/{event_id}/zones/{zone_id}/seatmap")
    async def zone_seatmap(event_id: uuid.UUID, zone_id: str, response: Response):
        """Layout of a zone and which seats are not free. Indicative: POST /v1/holds decides (SAD UC02)."""
        event = await events.public(event_id)
        zone = next((z for z in event.venue.zones if z.zone_id == zone_id), None)
        if zone is None:
            raise not_found("Zone not found for this event.")
        response.headers["Cache-Control"] = "no-store"
        taken, as_of = await cache.taken(str(event_id), zone_id)
        rows = await events.zone_layout(event.venue_id, zone_id)
        blocked = {s["seat_id"] for r in rows for s in r["seats"]} & set(event.blocked_seats)
        return {"event_id": str(event.id), "zone_id": zone.zone_id, "name": zone.name,
                "seat_count": zone.seat_count, "rows": rows, "off_sale": sorted(blocked),
                "unavailable": sorted(blocked | set(taken or [])), "as_of": as_of,
                "stale": is_stale(as_of, stale_sec)}

    @public.get("/events/{event_id}/availability")
    async def availability(event_id: uuid.UUID):
        """Disposable copy in redis-cache. Without it browsing still answers, marked stale (SAD 2.2).
        as_of is that of the oldest zone: it is what the answer as a whole can promise.

        The most requested route (1,000/s, M1): it reuses its last answer for a moment, and asks the database only
        about events without a copy, because reservation-service announces published events only."""
        now = time.monotonic()
        until, body = recent.get(event_id, (0.0, b""))
        if until <= now:
            zones = await cache.read(str(event_id))
            if not zones:
                await events.public(event_id)
            as_of = min((z["as_of"] for z in zones or []), default=None)
            body = json.dumps({"event_id": str(event_id), "zones": zones or [], "stale": is_stale(as_of, stale_sec),
                               "as_of": as_of}, separators=(",", ":")).encode()
            if len(recent) >= 1000:
                recent.clear()
            recent[event_id] = (now + memory_sec, body)
        return Response(body, media_type="application/json", headers={"Cache-Control": "no-store"})

    admin = APIRouter(prefix="/v1/manager/events")

    @admin.post("", status_code=201)
    async def create(body: EventCreate, user: Manager):
        return await events.create(user.user_id, body)

    @admin.get("")
    async def mine(user: Manager, limit: int = Query(default=20, ge=1, le=100),
                   cursor: str | None = Query(default=None, max_length=100)):
        return await events.mine(user.user_id, limit, _cursor(cursor))

    @admin.get("/{event_id}")
    async def read(event_id: uuid.UUID, user: Manager):
        return await events.read(user.user_id, event_id)

    @admin.patch("/{event_id}")
    async def update(event_id: uuid.UUID, body: EventUpdate, user: Manager):
        return await events.update(user.user_id, event_id, body)

    # SAD 3.2 actions. Another manager's event answers 404; a user token, 403 (Manager dependency).
    @admin.post("/{event_id}/publish")
    async def publish(event_id: uuid.UUID, user: Manager):
        return await events.publish(user.user_id, event_id)

    @admin.patch("/{event_id}/prices")
    async def prices(event_id: uuid.UUID, body: PricesUpdate, user: Manager):
        return await events.change_prices(user.user_id, event_id, body)

    @admin.post("/{event_id}/pause")
    async def pause(event_id: uuid.UUID, user: Manager):
        return await events.pause(user.user_id, event_id)

    @admin.post("/{event_id}/resume")
    async def resume(event_id: uuid.UUID, user: Manager):
        return await events.resume(user.user_id, event_id)

    @admin.post("/{event_id}/cancel", status_code=202)
    async def cancel(event_id: uuid.UUID, user: Manager):
        """Asynchronous (SAD S6): queue, reservation and payment act on event.status_changed."""
        return await events.cancel(user.user_id, event_id)

    app.include_router(public)
    app.include_router(admin)
