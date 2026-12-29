"""Consumers and publication of availability against real PostgreSQL."""
import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.handlers import HANDLERS, make_handlers
from app.topology import TYPES
from conftest import new_pass, uid
from ticketguard_common.messaging.consumer import PermanentError
from ticketguard_common.messaging.envelope import Envelope

S = [f"Z1-R1-S{n:02}" for n in range(1, 26)]
NOW = datetime.now(UTC)


def at(seconds):
    return NOW + timedelta(seconds=seconds)


def test_there_is_a_handler_for_each_bound_type():
    assert set(make_handlers(3)) == set(TYPES)


async def test_repeated_published_neither_frees_nor_duplicates(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    await e.hold(user, pass_id, S[:1])
    message = uuid.uuid4()
    assert await e.publish(message=message) is True
    assert await e.publish(message=message) is False  # duplicate
    assert await e.seats("HELD") == {S[0]} and len(await e.seats("FREE")) == 99


async def test_two_simultaneous_published(make):
    e = await make(selling=False)
    await asyncio.gather(*(e.publish(zones=2) for _ in range(4)))
    assert len(await e.seats("FREE")) == 200


async def test_layout_of_5000_seats_fits_in_the_statement_timeout(make):
    e = await make(selling=False)
    await e.publish(zones=4, rows=25, seats=50)
    assert len(await e.seats("FREE")) == 5000


async def test_status_out_of_order_and_final(make):
    e = await make(selling=False)

    async def state():
        return (await e.rows("SELECT sale_status FROM events WHERE event_id = :e"))[0][0]

    await e.status("PAUSED", at=at(10))  # before published
    await e.publish(at=at(0))
    await e.status("ON_SALE", at=at(5))
    assert await state() == "PAUSED"
    await e.status("ON_SALE", at=at(20))
    assert await state() == "ON_SALE"
    await e.status("CANCELLED", at=at(30))
    await e.status("ON_SALE", at=at(40))
    await e.publish(at=at(50))
    assert await state() == "CANCELLED"


async def test_the_most_recent_message_sets_the_opening(make):
    e = await make(selling=False)

    async def opens():
        return (await e.rows("SELECT sale_opens_at FROM events WHERE event_id = :e"))[0][0]

    e.opens = at(1000)
    await e.publish(at=at(10))
    e.opens = at(2000)
    await e.publish(at=at(5))
    await e.status("PAUSED", at=at(20))
    assert await opens() == at(1000)
    await e.status("ON_SALE", at=at(30))
    assert await opens() == at(2000)


async def test_friendship_symmetric_and_out_of_order(make):
    e = await make()
    a, b = uid(), uid()
    await e.befriend(a, b, kind="removed", at=at(20))
    await e.befriend(b, a, at=at(10))  # late: still removed
    pa, pb = await e.admit(a), await e.admit(b)
    r = await e.hold(a, pa, S[:2], [a, b])
    assert r.json()["reason"] == "not_friend"
    await e.befriend(b, a, at=at(30))
    r = await e.hold(a, pa, S[:2], [a, b])
    assert r.status_code == 201
    await e.cancel(a, r.json()["id"])
    assert (await e.hold(b, pb, S[:2], [a, b])).status_code == 201


async def test_admission_ended_before_granted(make):
    e = await make()
    user, pass_id = uid(), new_pass()
    await e.end(user, pass_id)
    await e.admit(user, pass_id)
    r = await e.hold(user, pass_id, S[:1])
    assert r.json()["code"] == "invalid_admission_pass"


async def test_an_accepted_hold_outlives_the_pass(make):
    """D6: leaving with an active hold; when it expires, hold.closed carries the old pass."""
    e = await make()
    [(user, old, _)] = await e.buyers(1)
    hold = (await e.hold(user, old, S[:1])).json()["id"]
    await e.end(user, old)
    new = await e.admit(user)
    assert (await e.hold(user, new, S[1:2])).json()["id"] == hold
    await e.expire(hold)
    await e.sweeper.step()
    [closed] = await e.outbox("hold.closed")
    assert (closed["pass_id"], closed["attempts"]) == (old, 1)
    assert (await e.hold(user, new, S[1:2])).json()["attempts_left"] == 3


@pytest.mark.parametrize("kind,data", [
    ("event.published", {"event_id": "x"}), ("event.published", {}),
    ("event.status_changed", {"event_id": str(uuid.uuid4()), "status": "OTHER"}),
    ("friendship.created", {"user_id": "x", "friend_id": "y", "since": "z"}),
    ("admission.granted", {"event_id": str(uuid.uuid4()), "user_id": str(uuid.uuid4()),
                           "pass_id": 3, "inactive_expires_at": "2026-01-01T00:00:00Z"}),
    ("admission.granted", {"event_id": str(uuid.uuid4()), "user_id": str(uuid.uuid4()),
                           "pass_id": "x" * 22, "inactive_expires_at": "2026-01-01T00:00:00"})])
async def test_body_outside_the_contract_goes_to_the_dlq(make, kind, data):
    e = await make(selling=False)
    envelope = Envelope(type=kind, producer="p", data=data)
    async with e.sessions() as session:
        with pytest.raises(PermanentError):
            await HANDLERS[kind](session, envelope)


# --- Availability -----------------------------------------------------------

async def test_availability_grouped_by_zone_with_monotonic_version(make):
    e = await make(selling=False)
    await e.publish(zones=2)
    await e.status()
    await e.availability.flush()
    buyers = await e.buyers(5)
    for (u, p, _), s in zip(buyers, S, strict=False):
        await e.hold(u, p, [s])
    await asyncio.gather(*(e.availability.flush() for _ in range(4)))  # two instances
    await e.availability.flush()
    hold = (await e.list(buyers[0][0])).json()["items"][0]["id"]
    await e.cancel(buyers[0][0], hold)
    await e.availability.flush()
    await e.availability.flush()  # publishes nothing without changes
    changed = await e.outbox("availability.changed")
    z1 = [(m["version"], m["available"], m["held"], m["sold"]) for m in changed
          if m["zone_id"] == "Z1"]
    assert z1 == [(1, 100, 0, 0), (2, 95, 5, 0), (3, 96, 4, 0)]
    assert [m["version"] for m in changed if m["zone_id"] == "Z2"] == [1]


async def test_a_failed_hold_notes_no_availability(make):
    e = await make()
    await e.availability.flush()
    [(a, pa, _), (b, pb, _)] = await e.buyers(2)
    await e.hold(a, pa, S[:1])
    await e.availability.flush()
    await e.hold(b, pb, S[:1])
    assert await e.rows("SELECT 1 FROM availability_changes WHERE event_id = :e") == []


async def test_a_quiet_event_is_announced_again_once(make):
    e = await make(selling=False)
    await e.publish(zones=2)
    await e.status()
    [(user, pass_id, _)] = await e.buyers(1)
    await e.hold(user, pass_id, S[:1])
    await e.availability.flush()
    assert (await e.outbox("availability.changed"))[0]["unavailable"] == S[:1]
    await e.availability.snapshot(quiet_only=True)
    assert await e.outbox("availability.snapshot") == []  # just announced

    await e.rows("UPDATE zones SET announced_at = now() - interval '11 s' WHERE event_id = :e AND zone_id = 'Z2'")
    await asyncio.gather(*(e.availability.snapshot(quiet_only=True) for _ in range(3)))
    [snapshot] = await e.outbox("availability.snapshot")
    assert [(x["zone_id"], x["version"], x["unavailable"]) for x in snapshot["zones"]] == [
        ("Z1", 2, S[:1]), ("Z2", 2, [])]

    await e.status("CANCELLED")
    await e.rows("UPDATE zones SET announced_at = NULL WHERE event_id = :e")
    await e.availability.snapshot(quiet_only=True)
    assert len(await e.outbox("availability.snapshot")) == 1


async def test_old_availability_messages_are_purged(make):
    e = await make()
    await e.availability.flush()
    await e.availability.snapshot()
    await e.rows("UPDATE outbox SET published_at = now() - interval '2 hours' "
                 "WHERE envelope->'data'->>'event_id' = :e2 AND type = 'availability.changed'", e2=e.id)
    await e.availability.purge()
    assert await e.outbox("availability.changed") == []
    assert len(await e.outbox("availability.snapshot")) == 1  # not published yet: never lost


async def test_snapshot_on_start(make):
    e = await make(selling=False)
    await e.publish(zones=2)
    await e.availability.flush()
    await e.availability.snapshot()
    [snapshot] = await e.outbox("availability.snapshot")
    assert [(x["zone_id"], x["version"], x["available"]) for x in snapshot["zones"]] == [
        ("Z1", 2, 100), ("Z2", 2, 100)]


async def test_sold_out_is_announced_once_when_the_last_seat_is_paid(make, psp):
    """IMP-53: a held seat is not sold; a cancelled ticket puts the event back on sale."""
    e = await make(selling=False)
    await e.publish(rows=1, seats=2)
    await e.status()

    async def announced():
        await asyncio.gather(*(e.availability.flush() for _ in range(3)))
        await e.availability.snapshot()
        return [m["sold_out"] for m in await e.outbox("event.sold_out")]

    first, _, _, a = await e.held(["Z1-R1-S01"])
    second, _, _, b = await e.held(["Z1-R1-S02"])
    assert (await e.pay(first, a)).status_code == 200
    assert await announced() == []  # nothing free, but one payment is still missing
    assert (await e.pay(second, b)).status_code == 200
    assert await announced() == [True]
    [(ticket,)] = await e.rows("SELECT id FROM tickets WHERE event_id = :e AND holder_id = :u", u=second)
    r = await e.clients[0].post(f"/v1/tickets/{ticket}/cancel", headers=e.headers(second))
    assert r.status_code == 200, r.text
    assert await announced() == [True, False]
