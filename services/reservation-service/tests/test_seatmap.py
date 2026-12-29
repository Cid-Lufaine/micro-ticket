"""GET /v1/seat-map/{eventId} (IMP-46): seats of an event that are not free."""
from conftest import uid

S = [f"Z1-R1-S{n:02}" for n in range(1, 26)]


async def seat_map(e, user, event=None, header=None):
    return await e.clients[0].get(f"/v1/seat-map/{event or e.id}", headers=e.headers(user, event=header))


async def test_marks_held_and_sold_and_frees_on_cancel(make, psp):
    e = await make(seat_map_cache_sec=0)
    viewer = uid()
    r = await seat_map(e, viewer)
    assert r.status_code == 200 and r.json()["unavailable"] == []
    assert r.json()["event_id"] == e.id and r.json()["as_of"].endswith("Z")
    held_by, _, _, held = await e.held(S[:2], friends=1)
    buyer, _, _, sold = await e.held(S[5:6])
    assert (await e.pay(buyer, sold)).status_code == 200
    assert (await seat_map(e, viewer)).json()["unavailable"] == [S[0], S[1], S[5]]
    assert (await e.cancel(held_by, held)).status_code == 204
    assert (await seat_map(e, viewer)).json()["unavailable"] == [S[5]]


async def test_answer_cached_for_a_moment(make):
    e = await make(seat_map_cache_sec=60)
    viewer = uid()
    assert (await seat_map(e, viewer)).json()["unavailable"] == []
    await e.held(S[:1])
    assert (await seat_map(e, viewer)).json()["unavailable"] == []  # same instance, within the TTL


async def test_unknown_event_or_different_header(make):
    e = await make()
    other = uid()
    r = await seat_map(e, uid(), event=other, header=other)
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    r = await seat_map(e, uid(), header=other)
    assert r.status_code == 422 and r.json()["code"] == "event_mismatch"
    r = await e.clients[0].get(f"/v1/seat-map/{e.id}", headers={"X-Event-ID": e.id})
    assert r.status_code == 401


async def test_only_the_seats_of_one_zone(make):
    e = await make(seat_map_cache_sec=60)
    await e.publish(zones=2)
    await e.held(S[:1])
    async def zone(zone_id):
        return await e.clients[0].get(f"/v1/seat-map/{e.id}", headers=e.headers(uid()), params={"zone_id": zone_id})
    assert (await zone("Z1")).json()["unavailable"] == [S[0]]
    assert (await zone("Z2")).json()["unavailable"] == []  # its own answer, not the one kept for Z1
    assert (await zone("Z9")).status_code == 404
