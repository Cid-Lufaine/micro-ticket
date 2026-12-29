"""catalog-service against real PostgreSQL and Redis: administration, messages and the public catalogue."""
import asyncio
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator, FormatChecker
from redis.asyncio import Redis
from referencing import Registry, Resource
from sqlalchemy import text

import app as package
from app import layouts
from app.api import install_api
from app.availability import AvailabilityCache
from app.events import EventService
from app.seed import run as seed, venue_id
from ticketguard_common.app import create_app
from ticketguard_common.db import install_db_error_handlers, make_engine, make_sessions, migration_check, upgrade
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.testing import user_token

URL, REDIS_URL = os.environ["TEST_DB_URL"], os.environ["TEST_REDIS_URL"]
SCHEMAS = [json.loads(p.read_text(encoding="utf-8")) for p in Path("/contracts/events").glob("*.json")]
REGISTRY = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in SCHEMAS)
VALIDATORS = {s["title"]: Draft202012Validator(s, registry=REGISTRY, format_checker=FormatChecker())
              for s in SCHEMAS}
THEATER = venue_id("CDMX", "Metropolitan Theater")
AUDITORIUM = venue_id("MTY", "Citibanamex Auditorium")


def token(role="manager", user=None):
    return {"Authorization": "Bearer " + user_token(user or str(uuid.uuid4()), role=role)}


@pytest.fixture(scope="session", autouse=True)
def schema():
    upgrade(Path(package.__file__).parent / "migrations", URL)
    assert seed(URL) >= 0
    assert seed(URL) == 0  # idempotent


class Api:
    def __init__(self, http, sessions, cache):
        self.http, self.sessions, self.cache = http, sessions, cache
        self.manager = token()
        self.day = 0

    def body(self, venue=THEATER, **extra):
        # A different day each time: R13 allows one show per venue and day.
        self.day += 1
        day = datetime(2030, 1, 1, 20, tzinfo=UTC) + timedelta(days=self.day + uuid.uuid4().int % 50_000)
        return {"venue_id": str(venue), "title": "Test show", "event_date": day.date().isoformat(),
                "starts_at": day.isoformat(), "sale_opens_at": (day - timedelta(days=10)).isoformat()} | extra

    async def prices(self, venue=THEATER):
        r = await self.http.get("/v1/venues")
        zones = next(v for v in r.json()["items"] if v["id"] == str(venue))["zones"]
        return [{"zone_id": z["zone_id"], "amount_minor": z["default_price_minor"]} for z in zones]

    async def create(self, venue=THEATER, headers=None, **extra):
        r = await self.http.post("/v1/manager/events", json=self.body(venue, **extra),
                                 headers=headers or self.manager)
        assert r.status_code == 201, r.text
        return r.json()

    async def patch(self, event_id, body, headers=None):
        return await self.http.patch(f"/v1/manager/events/{event_id}", json=body,
                                     headers=headers or self.manager)

    async def act(self, event_id, action, headers=None, json=None):
        """A SAD 3.2 action: publish, pause, resume, cancel (POST) or prices (PATCH)."""
        url = f"/v1/manager/events/{event_id}/{action}"
        if action == "prices":
            return await self.http.patch(url, json=json, headers=headers or self.manager)
        return await self.http.post(url, headers=headers or self.manager)

    async def outbox(self, event_id):
        async with self.sessions() as s:
            rows = (await s.execute(text(
                "SELECT envelope FROM outbox WHERE envelope->'data'->>'event_id' = :e ORDER BY id"),
                {"e": event_id})).scalars().all()
        return rows


@pytest.fixture
async def api():
    engine = make_engine(URL, pool_size=5)
    sessions = make_sessions(engine)
    redis = Redis.from_url(REDIS_URL, decode_responses=True)
    cache = AvailabilityCache(redis)
    app = create_app("catalog-service", log_level="WARNING")
    install_db_error_handlers(app)
    install_api(app, sessions, EventService(sessions), cache)
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://x")
    yield Api(http, sessions, cache)
    await http.aclose()
    await redis.aclose()
    await engine.dispose()


async def test_reference_data(api):
    cities = (await api.http.get("/v1/cities")).json()["items"]
    assert [c["id"] for c in cities] == ["GDL", "CDMX", "MTY"]
    venues = (await api.http.get("/v1/venues", params={"city": "MTY"})).json()["items"]
    assert [(v["shape"], v["venue_class"]) for v in venues] == [
        ("grand_stadium", "A"), ("stadium", "A"), ("auditorium", "B"), ("theater", "C")]
    assert all(v["capacity"] == sum(z["seat_count"] for z in v["zones"]) for v in venues)
    assert venues[0]["capacity"] == 20_000
    assert len({z["default_price_minor"] for z in venues[0]["zones"]}) == 6  # the six zones of SAD 1.1
    plan = (await api.http.get(f"/v1/venues/{venues[0]['id']}/plan")).json()
    assert plan["plan"]["shape"] == "grand_stadium" and "field" in plan["plan"]
    assert sum(len(r["seats"]) for z in plan["zones"] for r in z["rows"]) == venues[0]["capacity"]
    assert (await api.http.get(f"/v1/venues/{uuid.uuid4()}/plan")).status_code == 404


async def test_an_artist_offers_and_administers_only_their_own_events(api):
    artist = token("artist", str(uuid.uuid4()))
    event = await api.create(prices=await api.prices(), headers=artist)
    assert (await api.http.get(f"/v1/manager/events/{event['id']}", headers=api.manager)).status_code == 404
    assert (await api.http.get(f"/v1/manager/events/{event['id']}", headers=artist)).status_code == 200


async def test_only_managers_administer_and_foreign_events_are_404(api):
    r = await api.http.post("/v1/manager/events", json=api.body())
    assert r.status_code == 401
    r = await api.http.post("/v1/manager/events", json=api.body(), headers=token("user"))
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    event = await api.create()
    other = token()
    assert (await api.http.get(f"/v1/manager/events/{event['id']}", headers=other)).status_code == 404
    for action in ("publish", "pause", "resume", "cancel", "prices"):
        assert (await api.act(event["id"], action, headers=other,
                              json={"prices": [{"zone_id": "Z1", "amount_minor": 1}]})).status_code == 404
        r = await api.act(event["id"], action, headers=token("user"))
        assert r.status_code == 403 and r.json()["code"] == "forbidden"
    mine = (await api.http.get("/v1/manager/events", headers=api.manager)).json()["items"]
    assert event["id"] in [e["id"] for e in mine]


async def test_r13_one_show_per_venue_and_day(api):
    body = api.body()
    assert (await api.http.post("/v1/manager/events", json=body, headers=api.manager)).status_code == 201
    r = await api.http.post("/v1/manager/events", json=body, headers=token())
    assert r.status_code == 409 and r.json()["code"] == "venue_date_taken"


async def test_validation(api):
    r = await api.http.post("/v1/manager/events", headers=api.manager,
                            json=api.body(sale_opens_at="2031-01-01T00:00:00Z", starts_at="2030-01-01T00:00:00Z"))
    assert r.status_code == 422
    r = await api.http.post("/v1/manager/events", headers=api.manager,
                            json=api.body(prices=[{"zone_id": "NOPE", "amount_minor": 1}]))
    assert r.status_code == 422 and r.json()["code"] == "zone_not_found"
    r = await api.http.post("/v1/manager/events", headers=api.manager, json=api.body(blocked_seats=["X"]))
    assert r.status_code == 422 and r.json()["code"] == "seat_not_found"


async def test_publish_needs_every_price_and_sends_messages_in_contract(api):
    event = await api.create(AUDITORIUM, blocked_seats=["PC-R01-S01", "PC-R01-S02"])
    assert (await api.http.get(f"/v1/events/{event['id']}")).status_code == 404  # drafts are not public
    r = await api.act(event["id"], "publish")
    assert r.status_code == 422 and r.json()["code"] == "price_missing"
    assert await api.outbox(event["id"]) == []

    # In DRAFT prices change without any message: nothing has been published yet.
    assert (await api.act(event["id"], "prices", json={"prices": await api.prices(AUDITORIUM)})).status_code == 200
    assert await api.outbox(event["id"]) == []
    r = await api.act(event["id"], "publish")
    assert r.status_code == 200 and r.json()["status"] == "ON_SALE"
    published, changed = await api.outbox(event["id"])
    for message in (published, changed):
        VALIDATORS[message["type"]].validate(message)
        Envelope.model_validate(message)
    data = published["data"]
    seats = {s["seat_id"] for z in data["zones"] for r in z["rows"] for s in r["seats"]}
    venue = next(v for v in (await api.http.get("/v1/venues")).json()["items"] if v["id"] == str(AUDITORIUM))
    assert len(seats) == venue["capacity"] - 2 and "PC-R01-S01" not in seats
    assert data["owner_id"] and data["venue_class"] == "B" and data["cancellation_window_hours"] == 48
    assert changed["data"]["status"] == "ON_SALE"

    # R14: no price changes while ON_SALE; publishing twice is not a transition.
    r = await api.act(event["id"], "prices", json={"prices": [{"zone_id": "PC", "amount_minor": 1}]})
    assert r.status_code == 409 and r.json()["code"] == "prices_locked"
    r = await api.act(event["id"], "publish")
    assert r.status_code == 409 and r.json()["code"] == "invalid_transition"
    assert len(await api.outbox(event["id"])) == 2
    # The details PATCH no longer takes a status or prices: 422 instead of silently ignoring them.
    assert (await api.patch(event["id"], {"status": "PAUSED"})).status_code == 422
    assert (await api.patch(event["id"], {"prices": []})).status_code == 422
    # R12: the window buyers were sold under is fixed once published.
    r = await api.patch(event["id"], {"cancellation_window_hours": 24})
    assert r.status_code == 409 and r.json()["code"] == "invalid_transition"
    assert (await api.patch(event["id"], {"cancellation_window_hours": 48})).status_code == 200


async def test_pause_change_prices_resume_close_and_cancel(api):
    event = await api.create(prices=await api.prices())
    r = await api.act(event["id"], "pause")
    assert r.status_code == 409 and r.json()["code"] == "invalid_transition"  # still DRAFT
    assert (await api.act(event["id"], "publish")).status_code == 200
    assert (await api.act(event["id"], "pause")).json()["status"] == "PAUSED"
    r = await api.act(event["id"], "prices", json={"prices": [{"zone_id": "Z1", "amount_minor": 123_400}]})
    assert r.status_code == 200
    assert next(z for z in r.json()["zones"] if z["zone_id"] == "Z1")["price"]["amount_minor"] == 123_400
    assert (await api.act(event["id"], "resume")).json()["status"] == "ON_SALE"
    r = await api.act(event["id"], "resume")
    assert r.status_code == 409 and r.json()["code"] == "invalid_transition"
    later = (datetime.fromisoformat(event["sale_opens_at"]) + timedelta(hours=1)).isoformat()
    assert (await api.patch(event["id"], {"sale_opens_at": later})).status_code == 200

    messages = await api.outbox(event["id"])
    assert [m["type"] for m in messages] == ["event.published", "event.status_changed", "event.status_changed",
                                             "event.prices_changed", "event.status_changed", "event.status_changed"]
    assert [m["data"]["status"] for m in messages if m["type"] == "event.status_changed"] == [
        "ON_SALE", "PAUSED", "ON_SALE", "ON_SALE"]
    prices = next(m for m in messages if m["type"] == "event.prices_changed")["data"]["zones"]
    assert {z["zone_id"] for z in prices} == {"Z1", "Z2"}  # every zone, not only the changed one
    assert next(z for z in prices if z["zone_id"] == "Z1")["price"]["amount_minor"] == 123_400
    for message in messages:
        VALIDATORS[message["type"]].validate(message)

    # CLOSED is automatic once the event starts; a closed event cannot be cancelled or edited.
    starts = datetime.fromisoformat(event["starts_at"])
    assert await EventService(api.sessions).close_started(now=starts) >= 1
    assert (await api.http.get(f"/v1/events/{event['id']}")).json()["status"] == "CLOSED"
    assert (await api.outbox(event["id"]))[-1]["data"]["status"] == "CLOSED"
    r = await api.act(event["id"], "cancel")
    assert r.status_code == 409 and r.json()["code"] == "invalid_transition"
    assert (await api.patch(event["id"], {"genre": "pop"})).status_code == 409


async def test_an_event_without_blocked_seats_starts_empty(api):
    """What the manager console sends: only the scripts of the demo block seats."""
    event = await api.create(prices=await api.prices())
    assert (await api.act(event["id"], "publish")).status_code == 200
    plan = (await api.http.get(f"/v1/events/{event['id']}/plan", params={"view": "sections"})).json()
    assert all(z["on_sale"] == z["seat_count"] for z in plan["zones"])
    published = next(m for m in await api.outbox(event["id"]) if m["type"] == "event.published")
    assert sum(len(r["seats"]) for z in published["data"]["zones"] for r in z["rows"]) == event["venue"]["capacity"]


async def test_sections_have_a_floor_letter_and_old_data_gets_it(api):
    for shape, names in (("grand_stadium", {"101": "Section A01", "318": "Section C18"}),
                         ("stadium", {"101": "Section A01", "212": "Section B12"})):
        venue = next(v for v in (await api.http.get("/v1/venues", params={"city": "CDMX"})).json()["items"]
                     if v["shape"] == shape)
        assert names.items() <= {z["zone_id"]: z["name"] for z in venue["zones"]}.items()
    for shape in ("theater", "auditorium", "stadium", "grand_stadium"):
        assert max(len(z["rows"]) for z in layouts.build(shape)[0]) <= 26  # the client names the rows A to Z
    async with api.sessions.begin() as session:  # a database seeded by an earlier version
        await session.execute(text("UPDATE zones SET name = 'Section 101' WHERE zone_id = '101'"))
    assert await asyncio.to_thread(seed, URL) == 0
    async with api.sessions() as session:
        assert set(await session.scalars(text("SELECT name FROM zones WHERE zone_id = '101'"))) == {"Section A01"}


async def test_r16_a_started_event_is_not_put_on_sale(api):
    past = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    dates = {"event_date": (past - timedelta(hours=6)).date().isoformat(), "starts_at": past.isoformat(),
             "sale_opens_at": (past - timedelta(days=2)).isoformat()}
    r = await api.http.post("/v1/manager/events", headers=api.manager, json=api.body(**dates))
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    draft = await api.create(prices=await api.prices())
    paused = await api.create(prices=await api.prices())
    for action in ("publish", "pause"):
        assert (await api.act(paused["id"], action)).status_code == 200
    async with api.sessions.begin() as session:  # time goes by
        await session.execute(text("UPDATE events SET starts_at = now() - interval '1 second', "
                                   "sale_opens_at = now() - interval '2 days' WHERE id = ANY(:ids)"),
                              {"ids": [uuid.UUID(draft["id"]), uuid.UUID(paused["id"])]})
    for event, action in ((draft, "publish"), (paused, "resume")):
        r = await api.act(event["id"], action)
        assert r.status_code == 409 and r.json()["code"] == "invalid_transition"


async def test_r14_no_pause_within_48_hours(api):
    soon = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=30)
    event = await api.create(AUDITORIUM, prices=await api.prices(AUDITORIUM), event_date=(soon - timedelta(hours=6)).date().isoformat(),
                             starts_at=soon.isoformat(), sale_opens_at=(soon - timedelta(days=2)).isoformat())
    assert (await api.act(event["id"], "publish")).status_code == 200
    r = await api.act(event["id"], "pause")
    assert r.status_code == 409 and r.json()["code"] == "pause_window_closed"


async def test_r15_cancel_is_asynchronous_and_repeatable(api):
    draft = await api.create(prices=await api.prices())
    r = await api.act(draft["id"], "cancel")
    assert r.status_code == 202 and r.json()["status"] == "CANCELLED"
    assert await api.outbox(draft["id"]) == []  # never published: nobody else knows it

    event = await api.create(prices=await api.prices())
    await api.act(event["id"], "publish")
    for _ in range(2):
        r = await api.act(event["id"], "cancel")
        assert r.status_code == 202 and r.json()["status"] == "CANCELLED"
    statuses = [m["data"]["status"] for m in await api.outbox(event["id"]) if m["type"] == "event.status_changed"]
    assert statuses == ["ON_SALE", "CANCELLED"]
    for action in ("publish", "pause", "resume"):
        assert (await api.act(event["id"], action)).status_code == 409


async def test_public_catalogue(api):
    events = [await api.create(prices=await api.prices()) for _ in range(3)]
    for e in events:
        await api.act(e["id"], "publish")
    seen, cursor = [], None
    while True:
        r = await api.http.get("/v1/events", params={"city": "CDMX", "limit": 2} | ({"cursor": cursor} if cursor else {}))
        assert r.status_code == 200 and r.headers["cache-control"].startswith("public")
        seen += [e["id"] for e in r.json()["items"]]
        cursor = r.json()["next_cursor"]
        if not cursor:
            break
    assert {e["id"] for e in events} <= set(seen) and len(seen) == len(set(seen))

    # Genre: "other" by default, set on creation or later, and filterable.
    assert events[0]["genre"] == "other"
    jazz = await api.create(prices=await api.prices(), genre="jazz")
    await api.act(jazz["id"], "publish")
    assert (await api.patch(events[0]["id"], {"genre": "rock"})).json()["genre"] == "rock"
    listed = (await api.http.get("/v1/events", params={"genre": "jazz", "limit": 100})).json()["items"]
    assert jazz["id"] in {e["id"] for e in listed} and {e["genre"] for e in listed} == {"jazz"}
    assert (await api.http.get("/v1/events", params={"genre": "polka"})).status_code == 422
    assert (await api.http.post("/v1/manager/events", json=api.body(genre="polka"),
                                headers=api.manager)).status_code == 422

    r = await api.http.get(f"/v1/events/{events[0]['id']}/plan")
    assert r.headers["cache-control"] == "public, max-age=5"  # it carries prices, which can change (R14)
    plan = r.json()
    assert plan["plan"]["shape"] == "theater"
    assert {"seat_id", "number", "x", "y"} <= set(plan["zones"][0]["rows"][0]["seats"][0])
    light = await api.http.get(f"/v1/events/{events[0]['id']}/plan", params={"view": "sections"})
    assert light.headers["cache-control"] == "public, max-age=5" and len(light.content) < len(r.content) / 20
    assert "rows" not in light.json()["zones"][0] and light.json()["plan"] == plan["plan"]
    for z, full in zip(light.json()["zones"], plan["zones"]):
        assert (z["zone_id"], z["price"]) == (full["zone_id"], full["price"])
        assert z["seat_count"] == z["on_sale"] == sum(len(row["seats"]) for row in full["rows"])
        ends = [full["rows"][i]["seats"][j] for i, j in ((0, 0), (0, -1), (-1, -1), (-1, 0))]
        assert all([s["x"], s["y"]] in z["outline"] for s in ends)
    assert (await api.http.get(f"/v1/events/{events[0]['id']}/plan", params={"view": "x"})).status_code == 422
    zone = (await api.http.get(f"/v1/events/{events[0]['id']}/zones/Z1/seatmap")).json()
    assert zone["seat_count"] == sum(len(r["seats"]) for r in zone["rows"])
    assert (await api.http.get(f"/v1/events/{events[0]['id']}/zones/NOPE/seatmap")).status_code == 404


async def test_event_date_is_the_day_of_the_show_at_the_venue(api):
    """R13 is enforced on event_date, so it cannot be a different day from starts_at (UTC-6)."""
    async def create(day, starts):
        body = api.body(event_date=day, starts_at=starts, sale_opens_at="2031-01-01T00:00:00Z")
        return await api.http.post("/v1/manager/events", json=body, headers=api.manager)

    day = datetime(2100, 1, 1) + timedelta(days=uuid.uuid4().int % 50_000)
    date, after = day.date().isoformat(), (day + timedelta(days=1)).date().isoformat()
    assert (await create(after, f"{date}T20:00:00-06:00")).status_code == 422
    assert (await create(after, f"{after}T02:00:00Z")).status_code == 422  # 20:00 of the day before
    assert (await create(date, f"{after}T02:00:00Z")).status_code == 201
    r = await create(date, f"{date}T18:00:00-06:00")
    assert r.status_code == 409 and r.json()["code"] == "venue_date_taken"


async def test_a_manager_lists_their_events_in_pages(api):
    starts = [(datetime(2200, 1, 1, 20, tzinfo=UTC) + timedelta(days=uuid.uuid4().int % 50_000, microseconds=500_000))
              for _ in range(3)]
    mine = [(await api.create(starts_at=s.isoformat(), event_date=s.date().isoformat()))["id"] for s in starts]
    await api.create(headers=token())  # another manager's
    seen, cursor = [], None
    for _ in range(3):
        params = {"limit": 1} | ({"cursor": cursor} if cursor else {})
        page = (await api.http.get("/v1/manager/events", params=params, headers=api.manager)).json()
        seen += [e["id"] for e in page["items"]]
        cursor = page["next_cursor"]
    assert cursor is None and sorted(seen) == sorted(mine)
    for bad in ("x", f"2030-01-01T00:00:00_{uuid.uuid4()}"):
        r = await api.http.get("/v1/manager/events", params={"cursor": bad}, headers=api.manager)
        assert r.status_code == 400 and r.json()["code"] == "invalid_cursor"


async def test_filters_by_venue_class_and_date(api):
    small = await api.create(THEATER, prices=await api.prices(THEATER))
    medium = await api.create(AUDITORIUM, prices=await api.prices(AUDITORIUM))
    for e in (small, medium):
        await api.act(e["id"], "publish")

    async def listed(**params):
        r = await api.http.get("/v1/events", params={"limit": 100} | params)
        assert r.status_code == 200, r.text
        return r.json()["items"]

    assert {e["venue"]["venue_class"] for e in await listed(venue_class="B")} == {"B"}
    for shape in ("theater", "stadium", "grand_stadium"):  # class A holds two types: the class cannot tell them apart
        assert {e["venue"]["shape"] for e in await listed(shape=shape)} <= {shape}
    assert small["id"] in {e["id"] for e in await listed(shape="theater")}
    day = small["event_date"]
    found = await listed(venue_class="C", **{"from": day, "to": day})  # both ends included
    assert small["id"] in {e["id"] for e in found} and {e["event_date"] for e in found} == {day}
    after = (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()
    before = (datetime.fromisoformat(day) - timedelta(days=1)).date().isoformat()
    assert small["id"] not in {e["id"] for e in await listed(**{"from": after})}
    assert small["id"] not in {e["id"] for e in await listed(to=before)}
    for bad in ({"venue_class": "Z"}, {"shape": "circus"}, {"from": "soon"}):
        assert (await api.http.get("/v1/events", params=bad)).status_code == 422


async def test_availability_cache_keeps_the_newest_version(api):
    event = await api.create(prices=await api.prices())
    await api.act(event["id"], "publish")
    r = (await api.http.get(f"/v1/events/{event['id']}/availability")).json()
    assert r["stale"] is True and r["zones"] == []

    def zone(version, available):
        return {"zone_id": "Z1", "available": available, "held": 0, "sold": 450 - available,
                "version": version, "as_of": "2030-01-01T00:00:00Z"}

    def message(kind, data):
        return Envelope(type=kind, producer="reservation-service", data=data)

    await api.cache.on_changed(None, message("availability.changed", {"event_id": event["id"]} | zone(5, 400)))
    await api.cache.on_changed(None, message("availability.changed", {"event_id": event["id"]} | zone(3, 449)))
    await api.cache.on_snapshot(None, message("availability.snapshot", {
        "event_id": event["id"], "zones": [zone(5, 1), zone(1, 2) | {"zone_id": "Z2"}]}))
    r = (await api.http.get(f"/v1/events/{event['id']}/availability")).json()
    assert r["stale"] is False
    assert [(z["zone_id"], z["available"], z["version"]) for z in r["zones"]] == [("Z1", 400, 5), ("Z2", 2, 1)]


async def test_old_availability_is_stale_and_the_seat_map_shows_taken_seats(api):
    prices = await api.prices()
    plan = (await api.http.get(f"/v1/venues/{THEATER}/plan")).json()
    first, second, third = [s["seat_id"] for s in plan["zones"][0]["rows"][0]["seats"][:3]]
    event = await api.create(prices=prices, blocked_seats=[third])
    await api.act(event["id"], "publish")
    url = f"/v1/events/{event['id']}"
    before = (await api.http.get(f"{url}/zones/Z1/seatmap")).json()
    assert before["unavailable"] == [third] and before["stale"] is True and before["as_of"] is None
    assert before["off_sale"] == [third]
    light = (await api.http.get(f"{url}/plan", params={"view": "sections"})).json()["zones"]
    assert [z["seat_count"] - z["on_sale"] for z in light] == [1, 0]

    async def receive(version, age, **extra):
        as_of = (datetime.now(UTC) - timedelta(seconds=age)).isoformat().replace("+00:00", "Z")
        await api.cache.store(event["id"], [{"zone_id": z, "available": 1, "held": 1, "sold": 1, "version": version,
                                             "as_of": as_of} | (extra if z == "Z1" else {}) for z in ("Z1", "Z2")])
        availability = (await api.http.get(f"{url}/availability")).json()
        assert all("unavailable" not in z for z in availability["zones"])
        return availability, (await api.http.get(f"{url}/zones/Z1/seatmap")).json()

    availability, seats = await receive(1, 5, unavailable=[first, second])
    assert (availability["stale"], seats["stale"]) == (False, False)
    assert seats["unavailable"] == sorted([first, second, third])
    availability, seats = await receive(2, 31, unavailable=[first])
    assert (availability["stale"], seats["stale"]) == (True, True) and len(availability["zones"]) == 2
    assert seats["unavailable"] == sorted([first, third])
    _, seats = await receive(3, 0)  # a producer that only sends counts
    assert seats["as_of"] is None and seats["unavailable"] == [third]


async def test_city_name_also_for_events_created_by_the_previous_version(api):
    event = await api.create()
    assert event["city_name"] == event["venue"]["city"]
    async with api.sessions.begin() as session:  # what version 1.0.0 leaves
        await session.execute(text("UPDATE events SET city_name = NULL WHERE id = :e"), {"e": event["id"]})
    r = await api.http.get(f"/v1/manager/events/{event['id']}", headers=api.manager)
    assert r.json()["city_name"] == event["venue"]["city"]


async def test_a_newer_database_does_not_stop_this_version():
    """Update and rollback (SAD 4.7): migrations only add, so the previous version serves with the next schema."""
    migrations = Path(package.__file__).parent / "migrations"
    engine = make_engine(URL, pool_size=1)
    check = migration_check(engine, migrations)

    async def revision(value):
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": value})

    async with engine.connect() as conn:
        head = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
    try:
        await check()
        await revision("9999")
        await check()
        await asyncio.to_thread(upgrade, migrations, URL)  # the migration container of a rollback does nothing
        await check()
        await revision("0001")  # older than the image: its tables may be missing
        with pytest.raises(RuntimeError):
            await check()
    finally:
        await revision(head)
        await engine.dispose()


async def test_availability_is_reused_only_for_a_moment(api):
    event = await api.create(prices=await api.prices())
    url = f"/v1/events/{event['id']}/availability"
    app = create_app("catalog-service", log_level="WARNING")
    install_api(app, api.sessions, EventService(api.sessions), api.cache, memory_sec=0.3)

    async def announce(version, available):
        await api.cache.store(event["id"], [{"zone_id": "Z1", "available": available, "held": 0, "sold": 0,
                                             "version": version, "as_of": "2030-01-01T00:00:00Z"}])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://x") as http:
        assert (await http.get(url)).status_code == 404  # a draft, and the refusal is not remembered
        await api.act(event["id"], "publish")
        await announce(1, 10)
        assert (await http.get(url)).json()["zones"][0]["available"] == 10
        await announce(2, 9)
        assert (await http.get(url)).json()["zones"][0]["available"] == 10
        await asyncio.sleep(0.35)
        assert (await http.get(url)).json()["zones"][0]["available"] == 9


async def test_browsing_survives_without_redis(api):
    event = await api.create(prices=await api.prices())
    await api.act(event["id"], "publish")
    api.cache.redis.connection_pool.connection_kwargs.update(host="127.0.0.1", port=1)
    await api.cache.redis.connection_pool.disconnect()
    r = await api.http.get(f"/v1/events/{event['id']}/availability")
    assert r.status_code == 200 and r.json()["stale"] is True
    assert (await api.http.get(f"/v1/events/{event['id']}")).status_code == 200
    r = await api.http.get(f"/v1/events/{event['id']}/zones/Z1/seatmap")
    assert r.status_code == 200 and r.json()["stale"] is True
