"""Integration tests for profile-service endpoints."""
import json
import os
import time
import uuid
from pathlib import Path
from unittest.mock import patch

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import app as package
from app.db import get_db
from app.main import app
from app.services.profile_service import create_profile_from_event, on_user_registered
from ticketguard_common.db import upgrade
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import SqlProcessor

TEST_DB_URL = os.environ["TEST_DB_URL"]

engine = create_async_engine(TEST_DB_URL, poolclass=NullPool)
TestSession = async_sessionmaker(engine, expire_on_commit=False)

SCHEMAS = [json.loads(p.read_text(encoding="utf-8")) for p in Path("/contracts/events").glob("*.json")]
REGISTRY = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in SCHEMAS)
VALIDATORS = {s["title"]: Draft202012Validator(s, registry=REGISTRY, format_checker=FormatChecker())
              for s in SCHEMAS}


def bearer(user_id: uuid.UUID) -> dict:
    claims = {"sub": str(user_id), "role": "user", "verified": True, "exp": time.time() + 600}
    return {"Authorization": "Bearer " + jwt.encode(claims, "signature-not-verified-in-the-demo", "HS256")}


USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
OTHER_ID = uuid.UUID("00000000-0000-0000-0000-000000000002")


@pytest.fixture(scope="session", autouse=True)
def schema():
    upgrade(Path(package.__file__).parent / "migrations", TEST_DB_URL)


@pytest_asyncio.fixture(autouse=True)
async def setup_db():
    async with engine.begin() as conn:
        await conn.execute(text(
            "TRUNCATE profiles, friend_requests, friendships, outbox, processed_messages CASCADE"))
    yield


@pytest.fixture
def override_db():
    async def _get_db():
        async with TestSession() as session:
            yield session
    app.dependency_overrides[get_db] = _get_db
    yield
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def client(override_db):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def seeded_profile(override_db):
    async with TestSession() as db:
        await create_profile_from_event(db, USER_ID, "alice@example.com")
        await create_profile_from_event(db, OTHER_ID, "bob@example.com")


@pytest.mark.asyncio
async def test_get_profile_not_found(client):
    resp = await client.get(
        "/v1/profile/me", headers=bearer(USER_ID)
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_get_profile_success(client, seeded_profile):
    resp = await client.get(
        "/v1/profile/me", headers=bearer(USER_ID)
    )
    assert resp.status_code == 200
    assert resp.json()["email"] == "alice@example.com"


@pytest.mark.asyncio
async def test_update_profile(client, seeded_profile):
    resp = await client.patch(
        "/v1/profile/me",
        json={"name": "Alice", "city": "Mexico City"},
        headers=bearer(USER_ID),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Alice"
    assert data["city"] == "Mexico City"


@pytest.mark.asyncio
async def test_send_friend_request(client, seeded_profile):
    resp = await client.post(
        "/v1/friends/requests",
        json={"email": "bob@example.com"},
        headers=bearer(USER_ID),
    )
    assert resp.status_code == 202


@pytest.mark.asyncio
async def test_send_friend_request_nonexistent_email(client, seeded_profile):
    # R5: always 202 whether the email has an account or not
    resp = await client.post(
        "/v1/friends/requests",
        json={"email": "unknown@example.com"},
        headers=bearer(USER_ID),
    )
    assert resp.status_code == 202


@pytest.mark.asyncio
async def test_list_friends_empty(client, seeded_profile):
    resp = await client.get(
        "/v1/friends", headers=bearer(USER_ID)
    )
    assert resp.status_code == 200
    assert resp.json()["items"] == []


@pytest.mark.asyncio
async def test_health_live(client):
    resp = await client.get("/health/live")
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_create_profile_idempotent(override_db):
    async with TestSession() as db:
        await create_profile_from_event(db, USER_ID, "alice@example.com")
        await create_profile_from_event(db, USER_ID, "alice@example.com")  # no error


async def outbox() -> list[dict]:
    async with TestSession() as db:
        return list((await db.execute(text("SELECT envelope FROM outbox ORDER BY id"))).scalars())


@pytest.mark.asyncio
async def test_friendship_flow_publishes_messages_in_contract(client, seeded_profile):
    alice, bob = bearer(USER_ID), bearer(OTHER_ID)
    assert (await client.post("/v1/friends/requests", json={"email": "bob@example.com"},
                              headers=alice)).status_code == 202
    requests = (await client.get("/v1/friends/requests", headers=bob)).json()["items"]
    assert [r["sender_email"] for r in requests] == ["alice@example.com"]
    # Only the recipient can accept: anyone else gets 404.
    url = f"/v1/friends/requests/{requests[0]['request_id']}:accept"
    assert (await client.post(url, headers=alice)).status_code == 404
    r = await client.post(url, headers=bob)
    assert r.status_code == 200 and r.json()["friend_id"] == str(USER_ID)
    assert [f["friend_id"] for f in (await client.get("/v1/friends", headers=alice)).json()["items"]] == [
        str(OTHER_ID)]
    assert (await client.delete(f"/v1/friends/{OTHER_ID}", headers=alice)).status_code == 204
    assert (await client.delete(f"/v1/friends/{OTHER_ID}", headers=alice)).status_code == 404

    created, removed = await outbox()
    assert (created["type"], removed["type"]) == ("friendship.created", "friendship.removed")
    for message in (created, removed):
        VALIDATORS[message["type"]].validate(message)
    assert removed["data"]["since"] == created["data"]["since"]


@pytest.mark.asyncio
async def test_emails_follow_the_auth_service_rule(client, seeded_profile):
    # Reserved domains (.test) are valid accounts in auth-service, so they must be valid here.
    for address in (" Bob@Example.com ", "ana@ticketguard.test"):
        r = await client.post("/v1/friends/requests", json={"email": address}, headers=bearer(USER_ID))
        assert r.status_code == 202, r.text
    assert (await client.post("/v1/friends/requests", json={"email": "not-an-email"},
                              headers=bearer(USER_ID))).status_code == 422
    requests = (await client.get("/v1/friends/requests", headers=bearer(OTHER_ID))).json()["items"]
    assert len(requests) == 1  # " Bob@Example.com " reached bob@example.com


@pytest.mark.asyncio
async def test_errors_are_problem_json(client, seeded_profile):
    r = await client.get("/v1/profile/me")
    assert r.status_code == 401 and r.headers["content-type"] == "application/problem+json"
    r = await client.get("/v1/profile/me", headers=bearer(uuid.uuid4()))
    assert r.status_code == 404 and r.json()["code"] == "profile_not_found"


@pytest.mark.asyncio
async def test_user_registered_consumer_is_idempotent_and_links_invitations(client, seeded_profile):
    # An invitation to an email without an account yet (R5)...
    assert (await client.post("/v1/friends/requests", json={"email": "carol@example.com"},
                              headers=bearer(USER_ID))).status_code == 202
    carol = uuid.uuid4()
    message = Envelope(type="user.registered", producer="auth-service", data={
        "user_id": str(carol), "email": "carol@example.com", "role": "user",
        "registered_at": "2030-01-01T00:00:00Z"})
    VALIDATORS["user.registered"].validate(json.loads(message.model_dump_json()))
    processor = SqlProcessor("profile-service.events", TestSession)
    assert await processor.process(message, on_user_registered) is True
    assert await processor.process(message, on_user_registered) is False  # duplicate delivery
    # ...reaches the new account.
    requests = (await client.get("/v1/friends/requests", headers=bearer(carol))).json()["items"]
    assert [r["sender_email"] for r in requests] == ["alice@example.com"]


@pytest.mark.asyncio
async def test_demo_seed_backdates_friendships_once(seeded_profile):
    from datetime import datetime, timedelta, timezone

    from app.demo_seed import pairs_from_demo, seed_friendships

    demo = {"profiles": [{"user_id": str(OTHER_ID), "friends": [str(USER_ID)]},
                         {"user_id": str(USER_ID), "friends": [str(OTHER_ID)]}]}
    pairs = pairs_from_demo(demo)
    assert pairs == {(USER_ID, OTHER_ID)}  # one ordered pair for both directions
    since = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=30)
    async with TestSession() as db:
        assert await seed_friendships(db, pairs, since) == 1
    async with TestSession() as db:
        assert await seed_friendships(db, pairs, since) == 0  # idempotent
        stored = (await db.execute(text("SELECT since FROM friendships"))).scalars().all()
    assert stored == [since]
    (message,) = await outbox()
    assert message["type"] == "friendship.created"
    assert message["data"]["since"] == since.isoformat().replace("+00:00", "Z")
    VALIDATORS["friendship.created"].validate(message)

