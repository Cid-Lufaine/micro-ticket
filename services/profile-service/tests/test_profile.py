"""Integration tests for profile-service endpoints."""
import asyncio
import json
import os
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
from app.models.profile import FriendRequest, Friendship, Profile
from app.services.profile_service import create_profile_from_event, on_user_registered
from ticketguard_common.db import upgrade
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import SqlProcessor
from ticketguard_common.testing import user_token

TEST_DB_URL = os.environ["TEST_DB_URL"]

engine = create_async_engine(TEST_DB_URL, poolclass=NullPool)
TestSession = async_sessionmaker(engine, expire_on_commit=False)

SCHEMAS = [json.loads(p.read_text(encoding="utf-8")) for p in Path("/contracts/events").glob("*.json")]
REGISTRY = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in SCHEMAS)
VALIDATORS = {s["title"]: Draft202012Validator(s, registry=REGISTRY, format_checker=FormatChecker())
              for s in SCHEMAS}


def bearer(user_id: uuid.UUID, *, role: str = "user") -> dict:
    return {"Authorization": "Bearer " + user_token(str(user_id), role=role)}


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


@pytest.mark.asyncio
async def test_demo_seed_supports_recent_friends(seeded_profile):
    from datetime import datetime, timedelta, timezone

    from app.demo_seed import pairs_from_demo, seed_friendships

    demo = {"profiles": [{"user_id": str(OTHER_ID), "recent_friends": [str(USER_ID)]},
                         {"user_id": str(USER_ID), "recent_friends": [str(OTHER_ID)]}]}
    recent_pairs = pairs_from_demo(demo, "recent_friends")
    assert recent_pairs == {(USER_ID, OTHER_ID)}
    recent_since = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=4)
    async with TestSession() as db:
        assert await seed_friendships(db, recent_pairs, recent_since) == 1
        stored = (await db.execute(text("SELECT since FROM friendships"))).scalars().all()
    assert stored == [recent_since]


@pytest.mark.asyncio
async def test_friends_keyset_pagination(client, seeded_profile):
    # Deliberately assign UUIDs out of timestamp order + include a timestamp tie.
    base = datetime(2026, 6, 1, 12, 0, 0, 123456, tzinfo=timezone.utc)
    fids = [
        uuid.UUID("00000000-0000-0000-0000-000000000050"),
        uuid.UUID("00000000-0000-0000-0000-000000000040"),
        uuid.UUID("00000000-0000-0000-0000-000000000020"),
        uuid.UUID("00000000-0000-0000-0000-000000000030"),
        uuid.UUID("00000000-0000-0000-0000-000000000010"),
    ]
    timestamps = [
        base + timedelta(seconds=1),
        base + timedelta(seconds=2),
        base + timedelta(seconds=2),  # tie with previous; smaller UUID comes first
        base + timedelta(seconds=3),
        base + timedelta(seconds=4),
    ]
    async with TestSession() as db:
        friend_ids = [uuid.uuid4() for _ in fids]
        for idx, uid in enumerate(friend_ids):
            db.add(Profile(user_id=uid, email=f"f{idx}@example.com", name=f"Friend {idx}"))
        await db.flush()
        for uid, fid, ts in zip(friend_ids, fids, timestamps, strict=True):
            a, b = (USER_ID, uid) if str(USER_ID) < str(uid) else (uid, USER_ID)
            db.add(Friendship(friendship_id=fid, user_a_id=a, user_b_id=b, since=ts))
        await db.commit()

    seen = []
    cursor = None
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        r = await client.get("/v1/friends", params=params, headers=bearer(USER_ID))
        assert r.status_code == 200
        body = r.json()
        seen.extend(item["friendship_id"] for item in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    expected = [
        str(fid)
        for fid, _ in sorted(
            zip(fids, timestamps, strict=True), key=lambda pair: (pair[1], pair[0])
        )
    ]
    assert seen == expected


@pytest.mark.asyncio
async def test_friend_requests_keyset_pagination(client, seeded_profile):
    base = datetime(2026, 6, 1, 12, 0, 0, 654321, tzinfo=timezone.utc)
    expires = datetime.now(timezone.utc) + timedelta(days=7)
    rids = [
        uuid.UUID("00000000-0000-0000-0000-000000000090"),
        uuid.UUID("00000000-0000-0000-0000-000000000070"),
        uuid.UUID("00000000-0000-0000-0000-000000000080"),
        uuid.UUID("00000000-0000-0000-0000-000000000060"),
        uuid.UUID("00000000-0000-0000-0000-000000000050"),
    ]
    timestamps = [
        base + timedelta(seconds=1),
        base + timedelta(seconds=2),
        base + timedelta(seconds=2),  # tie
        base + timedelta(seconds=3),
        base + timedelta(seconds=4),
    ]
    async with TestSession() as db:
        senders = [uuid.uuid4() for _ in rids]
        for idx, sender in enumerate(senders):
            db.add(Profile(user_id=sender, email=f"s{idx}@example.com", name=f"Sender {idx}"))
        await db.flush()
        for sender, rid, ts in zip(senders, rids, timestamps, strict=True):
            db.add(FriendRequest(
                request_id=rid,
                sender_id=sender,
                recipient_email="alice@example.com",
                recipient_id=USER_ID,
                status="pending",
                expires_at=expires,
                created_at=ts,
            ))
        await db.commit()

    seen = []
    cursor = None
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        r = await client.get("/v1/friends/requests", params=params, headers=bearer(USER_ID))
        assert r.status_code == 200
        body = r.json()
        seen.extend(item["request_id"] for item in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    expected = [
        str(rid)
        for rid, _ in sorted(
            zip(rids, timestamps, strict=True), key=lambda pair: (pair[1], pair[0])
        )
    ]
    assert seen == expected


@pytest.mark.asyncio
async def test_invalid_cursor_returns_422(client, seeded_profile):
    bad_cursors = [
        "",
        "not-a-cursor",
        str(uuid.uuid4()),
        f"not-a-timestamp_{uuid.uuid4()}",
        f"2026-06-01T12:00:00_{uuid.uuid4()}",  # naive timestamp without timezone
        "2026-06-01T12:00:00Z_not-a-uuid",
        "x" * 120,
    ]
    for path in ("/v1/friends", "/v1/friends/requests"):
        for bad in bad_cursors:
            r = await client.get(path, params={"cursor": bad}, headers=bearer(USER_ID))
            assert r.status_code == 422, (path, bad, r.status_code, r.text)
            assert r.headers["content-type"] == "application/problem+json"
            assert r.json()["code"] == "invalid_cursor"


@pytest.mark.asyncio
async def test_accept_concurrent_respects_50_friend_limit_for_recipient(client, seeded_profile):
    # Give USER_ID 49 existing friends and 10 pending incoming requests, then accept all 10 concurrently.
    expires = datetime.now(timezone.utc) + timedelta(days=7)
    pending_ids = []
    async with TestSession() as db:
        existing_ids = [uuid.uuid4() for _ in range(49)]
        race_senders = [uuid.uuid4() for _ in range(10)]
        for i, uid in enumerate(existing_ids):
            db.add(Profile(user_id=uid, email=f"existing{i}@example.com"))
        for i, sender in enumerate(race_senders):
            db.add(Profile(user_id=sender, email=f"race{i}@example.com"))
        await db.flush()
        for uid in existing_ids:
            a, b = (USER_ID, uid) if str(USER_ID) < str(uid) else (uid, USER_ID)
            db.add(Friendship(user_a_id=a, user_b_id=b))
        for sender in race_senders:
            rid = uuid.uuid4()
            db.add(FriendRequest(
                request_id=rid,
                sender_id=sender,
                recipient_email="alice@example.com",
                recipient_id=USER_ID,
                status="pending",
                expires_at=expires,
            ))
            pending_ids.append(rid)
        await db.commit()

    responses = await asyncio.gather(*(
        client.post(f"/v1/friends/requests/{rid}:accept", headers=bearer(USER_ID))
        for rid in pending_ids
    ))
    assert Counter(r.status_code for r in responses) == {200: 1, 409: 9}
    assert all(r.json()["code"] == "friend_limit_reached" for r in responses if r.status_code == 409)

    async with TestSession() as db:
        total = await db.scalar(text(
            "SELECT count(*) FROM friendships WHERE user_a_id = :u OR user_b_id = :u"),
            {"u": USER_ID})
    assert total == 50
    assert len(await outbox()) == 1


@pytest.mark.asyncio
async def test_accept_concurrent_respects_50_friend_limit_for_sender(client, seeded_profile):
    # USER_ID (sender) has 49 friends and sent pending requests to 6 recipients who accept simultaneously.
    expires = datetime.now(timezone.utc) + timedelta(days=7)
    pairs = []
    async with TestSession() as db:
        existing_ids = [uuid.uuid4() for _ in range(49)]
        recips = [uuid.uuid4() for _ in range(6)]
        for i, uid in enumerate(existing_ids):
            db.add(Profile(user_id=uid, email=f"sexisting{i}@example.com"))
        for i, recip in enumerate(recips):
            db.add(Profile(user_id=recip, email=f"srecip{i}@example.com"))
        await db.flush()
        for uid in existing_ids:
            a, b = (USER_ID, uid) if str(USER_ID) < str(uid) else (uid, USER_ID)
            db.add(Friendship(user_a_id=a, user_b_id=b))
        for i, recip in enumerate(recips):
            rid = uuid.uuid4()
            db.add(FriendRequest(
                request_id=rid,
                sender_id=USER_ID,
                recipient_email=f"srecip{i}@example.com",
                recipient_id=recip,
                status="pending",
                expires_at=expires,
            ))
            pairs.append((rid, recip))
        await db.commit()

    responses = await asyncio.gather(*(
        client.post(f"/v1/friends/requests/{rid}:accept", headers=bearer(recip))
        for rid, recip in pairs
    ))
    assert Counter(r.status_code for r in responses) == {200: 1, 409: 5}
    assert all(r.json()["code"] == "friend_limit_reached" for r in responses if r.status_code == 409)

    async with TestSession() as db:
        total = await db.scalar(text(
            "SELECT count(*) FROM friendships WHERE user_a_id = :u OR user_b_id = :u"),
            {"u": USER_ID})
    assert total == 50
    assert len(await outbox()) == 1


@pytest.mark.asyncio
async def test_accept_same_request_concurrently_only_succeeds_once(client, seeded_profile):
    assert (await client.post(
        "/v1/friends/requests", json={"email": "bob@example.com"}, headers=bearer(USER_ID)
    )).status_code == 202
    req_id = (await client.get("/v1/friends/requests", headers=bearer(OTHER_ID))).json()["items"][0]["request_id"]

    responses = await asyncio.gather(*(
        client.post(f"/v1/friends/requests/{req_id}:accept", headers=bearer(OTHER_ID))
        for _ in range(5)
    ))
    assert Counter(r.status_code for r in responses) == {200: 1, 404: 4}
    assert len(await outbox()) == 1


@pytest.mark.asyncio
async def test_reject_friend_request(client, seeded_profile):
    assert (await client.post(
        "/v1/friends/requests", json={"email": "bob@example.com"}, headers=bearer(USER_ID)
    )).status_code == 202
    req_id = (await client.get("/v1/friends/requests", headers=bearer(OTHER_ID))).json()["items"][0]["request_id"]

    # Sender cannot reject their own outgoing request (404)
    assert (await client.post(f"/v1/friends/requests/{req_id}:reject", headers=bearer(USER_ID))).status_code == 404
    # Recipient rejects it (204)
    assert (await client.post(f"/v1/friends/requests/{req_id}:reject", headers=bearer(OTHER_ID))).status_code == 204
    # Repeating or accepting afterwards returns 404
    assert (await client.post(f"/v1/friends/requests/{req_id}:reject", headers=bearer(OTHER_ID))).status_code == 404
    assert (await client.post(f"/v1/friends/requests/{req_id}:accept", headers=bearer(OTHER_ID))).status_code == 404
    assert (await client.get("/v1/friends/requests", headers=bearer(OTHER_ID))).json()["items"] == []
    assert (await client.get("/v1/friends", headers=bearer(OTHER_ID))).json()["items"] == []


@pytest.mark.asyncio
async def test_artist_and_manager_cannot_use_friends_routes(client, seeded_profile):
    for role in ("artist", "manager"):
        headers = bearer(USER_ID, role=role)
        assert (await client.get("/v1/friends", headers=headers)).status_code == 403
        assert (await client.get("/v1/friends/requests", headers=headers)).status_code == 403
        assert (await client.post("/v1/friends/requests", json={"email": "bob@example.com"},
                                  headers=headers)).status_code == 403
        # Own profile remains accessible for artist/manager details
        assert (await client.get("/v1/profile/me", headers=headers)).status_code == 200


@pytest.mark.asyncio
async def test_friend_request_daily_limit_and_privacy_safe_dedup(client, seeded_profile):
    alice, bob = bearer(USER_ID), bearer(OTHER_ID)

    # 1) Send 1st request to Bob; Bob rejects it
    r1 = await client.post("/v1/friends/requests", json={"email": "bob@example.com"}, headers=alice)
    assert r1.status_code == 202 and r1.json()["daily_sent"] == 1 and r1.json()["daily_limit"] == 5
    req_id = (await client.get("/v1/friends/requests", headers=bob)).json()["items"][0]["request_id"]
    assert (await client.post(f"/v1/friends/requests/{req_id}:reject", headers=bob)).status_code == 204

    # 2) Re-sending to Bob within 24h after rejection returns identical 202 (zero leakage)
    #    and does NOT deliver a second request to Bob
    r1_dup = await client.post("/v1/friends/requests", json={"email": "bob@example.com"}, headers=alice)
    assert r1_dup.status_code == 202 and r1_dup.json()["message"] == r1.json()["message"]
    assert (await client.get("/v1/friends/requests", headers=bob)).json()["items"] == []

    # 3) Send 4 more distinct requests (reaching the 5/day limit — non-existent emails count too)
    for i in range(2, 6):
        ri = await client.post("/v1/friends/requests", json={"email": f"target{i}@external.test"}, headers=alice)
        assert ri.status_code == 202 and ri.json()["daily_sent"] == i

    # 4) 6th distinct request within 24h is blocked with 429 daily_request_limit_reached
    r6 = await client.post("/v1/friends/requests", json={"email": "target6@external.test"}, headers=alice)
    assert r6.status_code == 429 and r6.json()["code"] == "daily_request_limit_reached"

    # GET /v1/friends/requests reports sender's own daily quota
    quota = (await client.get("/v1/friends/requests", headers=alice)).json()
    assert quota["daily_sent"] == 5 and quota["daily_limit"] == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["pending", "expired", "rejected"])
async def test_asking_again_next_day_does_not_reveal_the_answer(client, seeded_profile, answer):
    alice, bob = bearer(USER_ID), bearer(OTHER_ID)
    ask = {"json": {"email": "bob@example.com"}, "headers": alice}
    assert (await client.post("/v1/friends/requests", **ask)).json()["daily_sent"] == 1
    if answer == "rejected":
        [request] = (await client.get("/v1/friends/requests", headers=bob)).json()["items"]
        await client.post(f"/v1/friends/requests/{request['request_id']}:reject", headers=bob)
    age = "8 days" if answer == "expired" else "25 hours"
    async with TestSession() as db:
        await db.execute(text(f"UPDATE friend_requests SET created_at = created_at - interval '{age}', "
                              f"expires_at = expires_at - interval '{age}'"))
        await db.commit()
    again = await client.post("/v1/friends/requests", **ask)
    assert (again.status_code, again.json()["daily_sent"]) == (202, 1)
    assert len((await client.get("/v1/friends/requests", headers=bob)).json()["items"]) == 1
