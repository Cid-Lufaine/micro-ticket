"""GET /v1/manager/events/{id}/sales (UC20): free, held and sold seats and revenue per zone, for the owner."""
import time

import jwt

from conftest import uid
from test_checkout import S, problem
from test_prices import reprice
from test_ticket_cancel import cancel


async def sales(e, user, role="manager", event=None, header=None):
    token = jwt.encode({"sub": user, "role": role, "verified": True, "exp": time.time() + 600}, "k" * 32)
    return await next(e._next).get(f"/v1/manager/events/{event or e.id}/sales", headers={
        "Authorization": f"Bearer {token}", "X-Event-ID": header or event or e.id})


async def owner_of(e):
    [(owner,)] = await e.rows("SELECT owner_id FROM events WHERE event_id = :e")
    return str(owner)


def zone(zone_id, free, held, sold, revenue):
    return {"zone_id": zone_id, "free": free, "held": held, "sold": sold,
            "revenue": {"amount_minor": revenue, "currency": "MXN"}}


async def test_totals_per_zone_follow_the_sale(make, psp):
    await psp()
    e = await make(selling=False)
    await e.publish(zones=2)
    await e.status()
    owner = await owner_of(e)
    first, _, _, hold = await e.held(S[:2], friends=1)
    assert (await e.pay(first, hold)).status_code == 200
    await reprice(e, Z1=1500)  # already sold seats keep the price paid
    second, _, _, hold = await e.held(S[2:3])
    assert (await e.pay(second, hold)).status_code == 200
    await e.held(["Z2-R1-S01"])

    body = (await sales(e, owner)).json()
    assert body["zones"] == [zone("Z1", 97, 0, 3, 3500), zone("Z2", 99, 1, 0, 0)]
    assert body["totals"] == {"free": 196, "held": 1, "sold": 3,
                              "revenue": {"amount_minor": 3500, "currency": "MXN"}}
    assert body["event_id"] == e.id and body["as_of"]

    [(ticket,)] = await e.rows("SELECT id FROM tickets WHERE event_id = :e AND holder_id = :u", u=second)
    assert (await cancel(e, second, ticket)).status_code == 200
    assert (await sales(e, owner)).json()["zones"][0] == zone("Z1", 98, 0, 2, 2000)
    # The seat sold again counts once.
    third, _, _, hold = await e.held(S[2:3])
    assert (await e.pay(third, hold)).status_code == 200
    assert (await sales(e, owner)).json()["zones"][0] == zone("Z1", 97, 0, 3, 3500)


async def test_only_the_owner_sees_them(make):
    e = await make()
    owner = await owner_of(e)
    r = await sales(e, owner, role="user")
    assert r.status_code == 403 and problem(r) == "forbidden"
    assert (await sales(e, uid())).status_code == 404
    assert (await sales(e, owner, event=uid())).status_code == 404
    r = await sales(e, owner, header=uid())
    assert r.status_code == 422 and problem(r) == "event_mismatch"
