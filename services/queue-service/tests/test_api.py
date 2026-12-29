"""API over HTTP against real Redis."""
import uuid

import httpx
import pytest
from redis.asyncio import Redis

from app.api import install_api, poll_after
from app.store import QueueStore
from ticketguard_common.app import create_app
from ticketguard_common.testing import user_token


def auth(user, verified=True, role="user"):
    return {"Authorization": f"Bearer {user_token(user, verified=verified, role=role)}"}


def client(store):
    app = create_app("queue-service")
    install_api(app, store)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://x")


@pytest.mark.parametrize("position,expected", [(1, 2), (400, 2), (401, 3), (1000, 5), (2000, 10),
                                               (60_000, 10)])
def test_poll_after(position, expected):
    assert poll_after(position, 50) == expected


async def test_http_flow(make):
    q = make()
    await q.publish()
    user = str(uuid.uuid4())
    url = f"/v1/queues/{q.event}/entries"
    async with client(q.store) as http:
        assert (await http.post(url)).status_code == 401
        r = await http.post(url, headers=auth(user, verified=False))
        assert (r.status_code, r.json()["code"]) == (403, "account_not_verified")
        r = await http.post(url, headers=auth(user))
        body = r.json()
        assert r.status_code == 202 and body["position"] == 1 and body["poll_after"] == 2
        assert body["status"] == "WAITING" and "admission_pass" not in body
        again = await http.post(url, headers=auth(user))
        assert again.status_code == 200 and again.json() == body
        mine = f"{url}/{body['entry_id']}"
        assert (await http.get(mine, headers=auth(user))).json() == body
        for method in ("GET", "DELETE"):  # somebody else's: 404, not 403
            r = await http.request(method, mine, headers=auth(str(uuid.uuid4())))
            assert (r.status_code, r.json()["code"]) == (404, "not_found")
        await q.status("ON_SALE")
        await q.tick()
        r = await http.get(mine, headers=auth(user))
        admitted = r.json()
        assert admitted["status"] == "ADMITTED" and len(admitted["admission_pass"]) == 22
        assert "inactive_expires_at" in admitted and "position" not in admitted
        assert r.headers["Cache-Control"] == "no-store"
        await q.hold(user, admitted["admission_pass"])
        assert "inactive_expires_at" not in (await http.get(mine, headers=auth(user))).json()
        assert (await http.delete(mine, headers=auth(user))).status_code == 204
        final = (await http.get(mine, headers=auth(user))).json()
        assert (final["status"], final["ended_reason"]) == ("DONE", "LEFT")


@pytest.mark.parametrize("role", ["artist", "manager"])
async def test_only_user_accounts_can_queue(make, role):
    q = make()
    await q.publish()
    user = str(uuid.uuid4())
    url = f"/v1/queues/{q.event}/entries"
    async with client(q.store) as http:
        for method, path in (("POST", url), ("GET", f"{url}/{uuid.uuid4()}"), ("DELETE", f"{url}/{uuid.uuid4()}")):
            r = await http.request(method, path, headers=auth(user, role=role))
            assert (r.status_code, r.json()["code"]) == (403, "forbidden")


async def test_errors(make):
    q = make()
    async with client(q.store) as http:
        url = f"/v1/queues/{q.event}/entries"

        async def join():
            return await http.post(url, headers=auth(str(uuid.uuid4())))

        r = await join()
        assert (r.status_code, r.json()["code"]) == (404, "event_not_found")
        await q.publish(capacity=1, opens_in=86_400)
        r = await join()
        assert (r.status_code, r.json()["code"]) == (409, "queue_not_open")
        await q.publish(capacity=1)
        for _ in range(3):
            assert (await join()).status_code == 202
        r = await join()
        assert (r.status_code, r.json()["code"]) == (503, "queue_full")
        assert int(r.headers["Retry-After"]) > 0
        await q.sold_out()
        r = await join()
        assert (r.status_code, r.json()["code"]) == (409, "sold_out")
        r = await http.post("/v1/queues/x/entries", headers=auth(str(uuid.uuid4())))
        assert (r.status_code, r.json()["code"]) == (422, "validation_error")


async def test_redis_down_answers_503(make):
    dead = Redis(host="127.0.0.1", port=1, decode_responses=True)
    async with client(QueueStore(dead, make().settings)) as http:
        r = await http.post(f"/v1/queues/{uuid.uuid4()}/entries", headers=auth(str(uuid.uuid4())))
    assert (r.status_code, r.json()["code"]) == (503, "service_unavailable")
    await dead.aclose()
