"""Scripts of the queue against real Redis."""
import asyncio
import json
import time
import uuid
from datetime import datetime
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

SCHEMAS = {p.name: json.loads(p.read_text(encoding="utf-8"))
           for p in Path("/contracts/events").glob("*.json")}
REGISTRY = Registry().with_resources(
    (s["$id"], Resource.from_contents(s)) for s in SCHEMAS.values())


def validate(message):
    Draft202012Validator(SCHEMAS[f"{message['type']}.v1.schema.json"], registry=REGISTRY,
                         format_checker=FormatChecker()).validate(message)


# --- Entry -----------------------------------------------------------------

async def test_unknown_event_and_queue_not_open(make):
    q = make(queue_opens_before_sale_min=15)
    assert (await q.join())[1] == "NOT_FOUND"
    await q.publish(opens_in=16 * 60)
    assert (await q.join())[1] == "NOT_OPEN"
    await q.publish(opens_in=14 * 60)
    assert (await q.join())[1] == "CREATED"


async def test_queue_open_one_hour_earlier_with_queue_opens_at(make):
    q = make(queue_opens_before_sale_min=15)
    await q.publish(opens_in=3600, opens_before_ms=3_600_000)
    _, code, entry = await q.join()
    assert code == "CREATED" and entry.status == "WAITING"
    await q.publish(opens_in=3600, opens_before_ms=59 * 60_000)
    assert (await q.join())[1] == "NOT_OPEN"


async def test_same_entry_and_position_on_refresh(make):
    q = make()
    await q.publish()
    joined = [await q.join() for _ in range(5)]
    for i, (user, _, entry) in enumerate(joined, 1):
        _, code, again = await q.join(user)
        assert code == "EXISTING" and again == entry and again.position == i
        assert await q.store.get(q.event, user, entry.fields["entry_id"]) == entry


async def test_simultaneous_joins_of_one_user_create_one_entry(make):
    q = make()
    await q.publish()
    user = str(uuid.uuid4())
    results = await asyncio.gather(*(q.join(user) for _ in range(100)))
    assert sorted(r[1] for r in results) == ["CREATED"] + ["EXISTING"] * 99
    assert len({r[2].fields["entry_id"] for r in results}) == 1
    assert await q.redis.zcard(q.key("waiting")) == 1


async def test_race_for_the_last_place_in_the_queue(make):
    q = make()
    await q.publish(capacity=10)
    codes = [r[1] for r in await asyncio.gather(*(q.join() for _ in range(80)))]
    assert codes.count("CREATED") == 30 and codes.count("FULL") == 50


async def test_the_limit_counts_the_admitted_and_is_freed(make):
    q = make()
    await q.publish(capacity=1)
    users = [(await q.join())[0] for _ in range(3)]
    await q.status("ON_SALE")
    await q.tick()
    assert await q.active() == 3
    assert (await q.join())[1] == "FULL"
    # Whoever is already inside still receives their entry when the queue is full.
    assert (await q.join(users[1]))[1] == "EXISTING"
    await q.store.leave(q.event, users[0], (await q.entry(users[0]))["entry_id"])
    assert (await q.join())[1] == "CREATED"


async def test_direct_entry_only_without_a_wait_and_with_budget(make):
    q = make(admission_cap_active_passes=2)
    await q.publish()
    assert (await q.join())[2].status == "WAITING"  # there is no ON_SALE yet
    await q.status("ON_SALE")
    assert (await q.join())[2].status == "WAITING"  # there is someone ahead
    await q.tick()
    assert await q.active() == 2
    assert (await q.join())[2].status == "WAITING"  # cap reached

    q = make()
    await q.selling()
    user, code, entry = await q.join()
    assert code == "CREATED" and entry.status == "ADMITTED" and entry.position is None
    granted = [m for m in await q.outbox() if m["data"]["user_id"] == user]
    assert [m["data"]["pass_id"] for m in granted] == [entry.fields["pass_id"]]
    validate(granted[0])


# --- Admission ---------------------------------------------------------------

async def test_rate_in_a_sliding_window_and_arrival_order(make):
    q = make(admission_rate_per_sec=20)
    await q.publish()
    users = [(await q.join())[0] for _ in range(60)]
    await q.status("ON_SALE")
    async with asyncio.timeout(10):
        while await q.active() < 60:  # much faster than the real worker
            await asyncio.gather(q.tick(), q.tick())
    entries = [await q.entry(u) for u in users]
    times = [int(e["admitted_at"]) for e in entries]
    assert times == sorted(times)
    for start in times:
        assert sum(start <= t < start + 1000 for t in times) <= 20
    assert 1900 <= times[-1] - times[0] < 4000
    assert len({e["pass_id"] for e in entries}) == 60


async def test_direct_entry_shares_the_rate(make):
    q = make(admission_rate_per_sec=10)
    await q.selling()
    users = [(await q.join())[0] for _ in range(50)]
    statuses = [(await q.entry(u))["status"] for u in users]
    assert statuses == ["ADMITTED"] * 2 + ["WAITING"] * 48  # burst: 0.2 s of rate


async def test_the_cap_is_never_exceeded_and_the_gap_is_reused(make):
    q = make(admission_rate_per_sec=1000, admission_cap_active_passes=7)
    await q.publish()
    users = [(await q.join())[0] for _ in range(20)]
    await q.status("ON_SALE")
    for _ in range(5):
        await q.tick()
        assert await q.active() == 7
    e = await q.entry(users[0])
    assert await q.hold(users[0], e["pass_id"], "closed", "PAID") == "APPLIED"
    await q.tick()
    assert await q.active() == 7 and (await q.entry(users[7]))["status"] == "ADMITTED"


async def test_admission_waits_for_on_sale_and_the_time_and_pauses(make):
    q = make()
    await q.publish()
    await q.join()
    assert (await q.tick())[1:3] == ["OPEN", 0]
    await q.status("ON_SALE", opens_in=0.3)
    assert (await q.tick())[1:3] == ["OPEN", 0]
    await asyncio.sleep(0.35)
    await q.status("PAUSED")
    assert (await q.tick())[1:3] == ["PAUSED", 0]
    assert (await q.join())[1] == "CREATED"  # joining is allowed while paused
    await q.status("ON_SALE")
    assert (await q.tick())[1:3] == ["ADMITTING", 2]


async def test_messages_sent_with_a_unique_id_and_the_right_date(make):
    q = make()
    await q.selling()
    for _ in range(8):
        await q.join()
    messages = await q.outbox()
    assert len({m["event_id"] for m in messages}) == len(messages) == 8
    for m in messages:
        validate(m)
        e = await q.entry(m["data"]["user_id"])
        for text, field in ((m["occurred_at"], "admitted_at"),
                            (m["data"]["inactive_expires_at"], "inactive_expires_at")):
            assert round(datetime.fromisoformat(text).timestamp() * 1000) == int(e[field])


# --- End of the pass ---------------------------------------------------------

async def test_leave(make):
    q = make()
    await q.publish()
    a, _, ea = await q.join()
    b, _, eb = await q.join()
    assert not await q.store.leave(q.event, b, ea.fields["entry_id"])  # somebody else's
    assert await q.store.leave(q.event, a, ea.fields["entry_id"])
    assert (await q.entry(a))["status"] == "LEFT" and not await q.outbox()
    await q.status("ON_SALE")
    await q.tick()
    for _ in range(2):  # repeatable
        assert await q.store.leave(q.event, b, eb.fields["entry_id"])
    e = await q.entry(b)
    assert e["status"] == "DONE" and await q.active() == 0
    ended = await q.outbox("admission.ended")
    assert [(m["data"]["pass_id"], m["data"]["reason"]) for m in ended] == [(e["pass_id"], "LEFT")]
    validate(ended[0])


async def test_joining_again_at_the_end_with_a_new_entry(make):
    q = make()
    await q.publish()
    user, _, old = await q.join()
    await q.join()
    await q.store.leave(q.event, user, old.fields["entry_id"])
    _, code, new = await q.join(user)
    assert code == "CREATED" and new.position == 2
    assert new.fields["entry_id"] != old.fields["entry_id"]
    assert "ended_reason" not in new.fields
    assert await q.redis.ttl(q.key(f"entry:{user}")) == -1
    assert await q.store.get(q.event, user, old.fields["entry_id"]) is None


async def test_inactivity_with_margin_and_the_hold_stops_it(make):
    q = make(inactivity_limit_sec=0.2, inactivity_grace_sec=0.6)
    await q.selling()
    idle, _, _ = await q.join()
    busy, _, e2 = await q.join()
    closed, _, e3 = await q.join()
    await q.hold(busy, e2.fields["pass_id"])
    # hold.closed ahead of hold.created: it also proves that there was a hold.
    await q.hold(closed, e3.fields["pass_id"], "closed", "EXPIRED", 1)
    await asyncio.sleep(0.3)  # past the limit, inside the margin
    assert (await q.tick())[3] == 0
    await asyncio.sleep(0.6)
    assert (await q.tick(expire=False))[3] == 0  # start: nobody is expired yet
    assert (await q.tick())[3] == 1
    assert [(await q.entry(u))["status"] for u in (idle, busy, closed)] == [
        "EXPIRED", "ADMITTED", "ADMITTED"]
    ended = await q.outbox("admission.ended")
    assert [(m["data"]["user_id"], m["data"]["reason"]) for m in ended] == [(idle, "INACTIVE")]


async def test_hold_closed_ends_the_pass_only_with_paid_or_three_attempts(make):
    q = make()
    await q.selling()
    paid, _, a = await q.join()
    tries, _, b = await q.join()
    for reason, n in (("EXPIRED", 1), ("PLATFORM_FAILURE", 1), ("PAYMENT_DECLINED", 2)):
        await q.hold(tries, b.fields["pass_id"], "closed", reason, n)
        assert (await q.entry(tries))["status"] == "ADMITTED"
    await q.hold(tries, b.fields["pass_id"], "closed", "CANCELLED_BY_USER", 3)
    await q.hold(paid, a.fields["pass_id"], "closed", "PAID", 2)
    assert await q.active() == 0
    ended = {m["data"]["user_id"]: m for m in await q.outbox("admission.ended")}
    assert ended[tries]["data"]["reason"] == "ATTEMPTS_EXHAUSTED"
    assert ended[paid]["data"]["reason"] == "PAID"
    for m in await q.outbox():
        validate(m)


async def test_d6_a_pass_that_is_not_valid_has_no_effect(make):
    q = make()
    await q.selling()
    user, _, first = await q.join()
    old = first.fields["pass_id"]
    await q.store.leave(q.event, user, first.fields["entry_id"])

    async def snapshot():
        return (await q.entry(user), await q.outbox(), await q.active(),
                await q.redis.zrange(q.key("inactive"), 0, -1, withscores=True))

    async def ignored():
        before = await snapshot()
        for kind, reason, n in (("created", "", 0), ("closed", "EXPIRED", 1),
                                ("closed", "PAID", 0), ("closed", "PAYMENT_DECLINED", 3)):
            message = str(uuid.uuid4())
            assert await q.hold(user, old, kind, reason, n, message) == "IGNORED"
            assert await q.redis.exists(f"processed:{message}")  # recorded
            assert await q.hold(user, old, kind, reason, n, message) == "DUPLICATE"
        assert await snapshot() == before

    await ignored()  # DONE: the pass matches, but it is no longer valid
    await q.status("PAUSED")
    await q.join(user)
    await ignored()  # WAITING
    await q.status("ON_SALE")
    await q.tick()
    assert (await q.entry(user))["status"] == "ADMITTED"
    await ignored()  # ADMITTED with another pass
    assert await q.hold(str(uuid.uuid4()), old) == "IGNORED"  # user without an entry


# --- Life cycle of the event -------------------------------------------------

async def test_duplicated_and_out_of_order_messages(make):
    q = make()
    assert await q.status("ON_SALE", at=1000) == "OK"  # before published
    assert (await q.join())[1] == "NOT_FOUND"
    assert await q.publish(capacity=5, at=900, message="m") == "OK"
    assert await q.publish(capacity=9, at=900, message="m") == "DUPLICATE"
    assert (await q.join())[2].status == "ADMITTED"
    assert await q.publish(capacity=9, at=800) == "STALE"
    assert await q.status("PAUSED", at=999) == "STALE"
    meta = await q.redis.hgetall(q.key("meta"))
    assert (meta["capacity"], meta["max_entries"], meta["sale_status"]) == ("5", "15", "ON_SALE")


async def test_a_tick_before_the_capacity_is_known_does_not_fail(make):
    q = make()
    await q.status("ON_SALE")
    assert (await q.tick())[1:3] == ["UNKNOWN", 0]


async def test_cancellation_closes_the_queue_and_ends_the_passes_in_batches(make):
    q = make(admission_cap_active_passes=5, admission_rate_per_sec=1000)
    await q.publish()
    users = [(await q.join())[0] for _ in range(450)]
    await q.status("ON_SALE")
    await q.tick()
    await q.status("CANCELLED")
    assert (await q.join())[1] == "NOT_OPEN"
    for _ in range(3):
        result = await q.tick()
    assert result[1] == "ENDED"
    entries = [await q.entry(u) for u in users]
    assert [e["status"] for e in entries] == ["DONE"] * 5 + ["LEFT"] * 445
    assert {e["ended_reason"] for e in entries} == {"EVENT_CANCELLED"}
    assert len(await q.outbox("admission.ended")) == 5
    assert not await q.redis.sismember("q:events", q.event)
    assert await q.status("ON_SALE") == "TERMINAL"
    await q.publish()
    assert (await q.join())[1] == "NOT_OPEN"


async def test_closing_the_sale_does_not_end_the_passes(make):
    q = make(admission_cap_active_passes=1)
    await q.publish()
    a, b = [(await q.join())[0] for _ in range(2)]
    await q.status("ON_SALE")
    await q.tick()
    await q.status("CLOSED")
    assert (await q.tick())[1] == "CLOSED"
    assert (await q.entry(a))["status"] == "ADMITTED"
    assert (await q.entry(b))["ended_reason"] == "EVENT_CLOSED"


# --- Sold out (IMP-53) -------------------------------------------------------

async def test_sold_out_empties_the_queue_and_the_passes(make):
    q = make(admission_cap_active_passes=5, admission_rate_per_sec=1000)
    await q.publish()
    users = [(await q.join())[0] for _ in range(450)]
    await q.status("ON_SALE")
    await q.tick()
    # The last buyer: the ticket is known, their hold.closed is still on its way.
    await q.store.ticket(f"processed:{uuid.uuid4()}", q.event, users[0], users[0], str(uuid.uuid4()), "S1")
    assert await q.sold_out() == "OK"
    for _ in range(3):
        result = await q.tick()
    assert result[1] == "SOLD_OUT" and result[4:6] == [0, 0]
    entries = [await q.entry(u) for u in users]
    assert [(e["status"], e["ended_reason"]) for e in entries] == (
        [("DONE", "PAID")] + [("DONE", "SOLD_OUT")] * 4 + [("LEFT", "SOLD_OUT")] * 445)
    ended = await q.outbox("admission.ended")
    assert sorted(m["data"]["reason"] for m in ended) == ["PAID"] + ["SOLD_OUT"] * 4
    for message in ended:
        validate(message)
    assert (await q.join())[1] == "SOLD_OUT"


async def test_the_queue_empties_also_while_the_sale_is_paused(make):
    q = make()
    await q.publish()
    user = (await q.join())[0]
    await q.status("PAUSED")
    await q.sold_out()
    await q.tick()
    assert (await q.entry(user))["ended_reason"] == "SOLD_OUT"


async def test_a_returned_ticket_reopens_the_queue_and_old_messages_do_nothing(make):
    q = make()
    await q.selling()
    now = time.time()
    await q.sold_out(at=now)
    assert (await q.join())[1] == "SOLD_OUT"
    assert await q.sold_out(False, at=now + 1) == "OK"
    assert await q.sold_out(True, at=now) == "STALE"
    _, code, entry = await q.join()
    assert code == "CREATED" and entry.status == "ADMITTED"
