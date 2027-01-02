"""GET /v1/beneficiaries/{eventId} (IMP-49): who a user can buy seats for."""
from datetime import UTC, datetime, timedelta

from conftest import uid

S = [f"Z1-R1-S{n:02}" for n in range(1, 26)]


async def people(e, user, event=None, header=None):
    return await e.clients[0].get(f"/v1/beneficiaries/{event or e.id}", headers=e.headers(user, event=header))


def state(body):
    return {p["user_id"]: p.get("reason", "ok") for p in body["people"]}


async def test_marks_who_has_a_seat_and_recent_friendships(make):
    e = await make()
    [(me, _, [_, seated, free])] = await e.buyers(1, friends=2)
    recent = uid()
    await e.befriend(recent, me, hours=1)  # R4: less than 24 h before the sale
    r = await people(e, me)
    body = r.json()
    assert r.status_code == 200 and body["can_buy"] is True and body["event_id"] == e.id
    assert body["people"][0] == {"user_id": me, "is_self": True, "available": True}
    assert state(body) == {me: "ok", seated: "ok", free: "ok", recent: "friendship_too_recent"}
    # The friend holds their own seat: one can no longer be bought for them (I2).
    pass_id = await e.admit(seated)
    assert (await e.hold(seated, pass_id, S[:1])).status_code == 201
    body = (await people(e, me)).json()
    assert state(body)[seated] == "has_seat" and body["can_buy"] is True


async def test_friends_who_have_not_done_the_simulated_check(make):
    e = await make()
    me, friend = uid(), uid()
    await e.befriend(me, friend)
    assert state((await people(e, me)).json()) == {me: "ok", friend: "not_verified"}
    now = datetime.now(UTC)
    await e.check_identity(friend, at=now)
    assert state((await people(e, me)).json())[friend] == "ok"
    await e.check_identity(friend, False, at=now - timedelta(seconds=5))  # late message: it does not win
    assert state((await people(e, me)).json())[friend] == "ok"
    await e.check_identity(friend, False, at=now + timedelta(seconds=5))
    assert state((await people(e, me)).json())[friend] == "not_verified"


async def test_after_their_purchase_they_can_no_longer_buy(make, psp):
    e = await make()
    buyer, _, _, hold = await e.held(S[:1])
    assert (await e.pay(buyer, hold)).status_code == 200
    body = (await people(e, buyer)).json()
    assert body["can_buy"] is False and state(body)[buyer] == "has_seat"


async def test_received_from_a_friend(make, psp):
    e = await make()
    [(ana, pass_id, [_, bruno])] = await e.buyers(1, friends=1)
    r = await e.hold(ana, pass_id, S[:2], [ana, bruno])
    assert (await e.pay(ana, r.json()["id"])).status_code == 200
    await e.check_identity(ana)
    body = (await people(e, bruno)).json()
    assert body["can_buy"] is True  # Bruno did not buy: they can make their own purchase for other friends
    assert state(body) == {bruno: "has_seat", ana: "has_seat"}


async def test_unknown_event_or_different_header(make):
    e = await make()
    other = uid()
    r = await people(e, uid(), event=other, header=other)
    assert (r.status_code, r.json()["code"]) == (404, "not_found")
    r = await people(e, uid(), header=other)
    assert (r.status_code, r.json()["code"]) == (422, "event_mismatch")
