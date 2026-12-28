"""catalog-service against real PostgreSQL and Redis: administration, messages and the public catalogue."""
import json
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pytest
from jsonschema import Draft202012Validator, FormatChecker
from redis.asyncio import Redis
from referencing import Registry, Resource
from sqlalchemy import text

import app as package
from app.api import install_api
from app.availability import AvailabilityCache
from app.events import EventService
from app.seed import run as seed, venue_id
from ticketguard_common.app import create_app
from ticketguard_common.db import install_db_error_handlers, make_engine, make_sessions, upgrade
from ticketguard_common.messaging.envelope import Envelope

URL, REDIS_URL = os.environ["TEST_DB_URL"], os.environ["TEST_REDIS_URL"]
SCHEMAS = [json.loads(p.read_text(encoding="utf-8")) for p in Path("/contracts/events").glob("*.json")]
REGISTRY = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in SCHEMAS)
VALIDATORS = {s["title"]: Draft202012Validator(s, registry=REGISTRY, format_checker=FormatChecker())
              for s in SCHEMAS}
THEATER = venue_id("CDMX", "Metropolitan Theater")
AUDITORIUM = venue_id("MTY", "Citibanamex Auditorium")


def token(role="manager", user=None):
    claims = {"sub": user or str(uuid.uuid4()), "role": role, "verified": True, "exp": time.time() + 600}
    return {"Authorization": "Bearer " + jwt.encode(claims, "signature-not-verified-in-the-demo-x", algorithm="HS256")}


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
        ("stadium", "A"), ("auditorium", "B"), ("theater", "C")]
    assert all(v["capacity"] == sum(z["seat_count"] for z in v["zones"]) for v in venues)
    plan = (await api.http.get(f"/v1/venues/{venues[0]['id']}/plan")).json()
    assert plan["plan"]["shape"] == "stadium" and "field" in plan["plan"]
    assert sum(len(r["seats"]) for z in plan["zones"] for r in z["rows"]) == venues[0]["capacity"]
    assert (await api.http.get(f"/v1/venues/{uuid.uuid4()}/plan")).status_code == 404


async def test_only_managers_administer_and_foreign_events_are_404(api):
    r = await api.http.post("/v1/manager/events", json=api.body())
    assert r.status_code == 401
    r = await api.http.post("/v1/manager/events", json=api.body(), headers=token("user"))
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    event = await api.create()
    other = token()
    assert (await api.http.get(f"/v1/manager/events/{event['id']}", headers=other)).status_code == 404
    assert (await api.patch(event["id"], {"status": "CANCELLED"}, headers=other)).status_code == 404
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
    r = await api.patch(event["id"], {"status": "ON_SALE"})
    assert r.status_code == 422 and r.json()["code"] == "price_missing"
    assert await api.outbox(event["id"]) == []

    assert (await api.patch(event["id"], {"prices": await api.prices(AUDITORIUM)})).status_code == 200
    r = await api.patch(event["id"], {"status": "ON_SALE"})
    assert r.status_code == 200 and r.json()["status"] == "ON_SALE"
    published, changed = await api.outbox(event["id"])
    for message in (published, changed):
        VALIDATORS[message["type"]].validate(message)
        Envelope.model_validate(message)
    data = published["data"]
    seats = {s["seat_id"] for z in data["zones"] for r in z["rows"] for s in r["seats"]}
    venue = next(v for v in (await api.http.get("/v1/venues")).json()["items"] if v["id"] == str(AUDITORIUM))
    assert len(seats) == venue["capacity"] - 2 and "PC-R01-S01" not in seats
    assert data["owner_id"] and data["venue_class"] == "B"
    assert changed["data"]["status"] == "ON_SALE"

    # Frozen once published; a repeated status is not a change.
    r = await api.patch(event["id"], {"prices": [{"zone_id": "PC", "amount_minor": 1}]})
    assert r.status_code == 409 and r.json()["code"] == "event_published"
    assert (await api.patch(event["id"], {"status": "ON_SALE"})).status_code == 200
    assert len(await api.outbox(event["id"])) == 2


async def test_status_machine_and_sale_date_changes(api):
    event = await api.create(prices=await api.prices())
    r = await api.patch(event["id"], {"status": "PAUSED"})
    assert r.status_code == 409 and r.json()["code"] == "invalid_transition"
    for status in ("ON_SALE", "PAUSED", "ON_SALE"):
        assert (await api.patch(event["id"], {"status": status})).status_code == 200
    later = (datetime.fromisoformat(event["sale_opens_at"]) + timedelta(hours=1)).isoformat()
    assert (await api.patch(event["id"], {"sale_opens_at": later})).status_code == 200
    assert (await api.patch(event["id"], {"status": "CLOSED"})).status_code == 200
    assert (await api.patch(event["id"], {"status": "ON_SALE"})).status_code == 409
    messages = await api.outbox(event["id"])
    assert [m["type"] for m in messages] == ["event.published"] + ["event.status_changed"] * 5
    assert [m["data"]["status"] for m in messages[1:]] == ["ON_SALE", "PAUSED", "ON_SALE", "ON_SALE", "CLOSED"]
    for message in messages:
        VALIDATORS[message["type"]].validate(message)


async def test_public_catalogue(api):
    events = [await api.create(prices=await api.prices()) for _ in range(3)]
    for e in events:
        await api.patch(e["id"], {"status": "ON_SALE"})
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
    await api.patch(jazz["id"], {"status": "ON_SALE"})
    assert (await api.patch(events[0]["id"], {"genre": "rock"})).json()["genre"] == "rock"
    listed = (await api.http.get("/v1/events", params={"genre": "jazz", "limit": 100})).json()["items"]
    assert jazz["id"] in {e["id"] for e in listed} and {e["genre"] for e in listed} == {"jazz"}
    assert (await api.http.get("/v1/events", params={"genre": "polka"})).status_code == 422
    assert (await api.http.post("/v1/manager/events", json=api.body(genre="polka"),
                                headers=api.manager)).status_code == 422

    plan = (await api.http.get(f"/v1/events/{events[0]['id']}/plan")).json()
    assert plan["plan"]["shape"] == "theater"
    assert {"seat_id", "number", "x", "y"} <= set(plan["zones"][0]["rows"][0]["seats"][0])
    zone = (await api.http.get(f"/v1/events/{events[0]['id']}/zones/Z1/seatmap")).json()
    assert zone["seat_count"] == sum(len(r["seats"]) for r in zone["rows"])
    assert (await api.http.get(f"/v1/events/{events[0]['id']}/zones/NOPE/seatmap")).status_code == 404


async def test_availability_cache_keeps_the_newest_version(api):
    event = await api.create(prices=await api.prices())
    await api.patch(event["id"], {"status": "ON_SALE"})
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


async def test_browsing_survives_without_redis(api):
    event = await api.create(prices=await api.prices())
    await api.patch(event["id"], {"status": "ON_SALE"})
    api.cache.redis.connection_pool.connection_kwargs.update(host="127.0.0.1", port=1)
    await api.cache.redis.connection_pool.disconnect()
    r = await api.http.get(f"/v1/events/{event['id']}/availability")
    assert r.status_code == 200 and r.json()["stale"] is True
    assert (await api.http.get(f"/v1/events/{event['id']}")).status_code == 200
