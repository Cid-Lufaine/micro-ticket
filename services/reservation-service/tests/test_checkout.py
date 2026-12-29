"""Checkout, confirmation, reconciliation and compensation against real services: PostgreSQL,
payment-service, psp-sim and RabbitMQ. Failures are injected with /psp/admin/faults."""
import asyncio
import os
import time
import uuid
from collections import Counter
from datetime import datetime

import pytest
from app.handlers import make_handlers
from app.payments import Payment
from app.settlement import settle
from app.topology import QUEUE
from conftest import METHOD, uid
from sqlalchemy import text

from ticketguard_common.messaging.consumer import Consumer, PermanentError
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import SqlProcessor

S = [f"Z1-R1-S{n:02}" for n in range(1, 26)]
DEAD = "http://127.0.0.1:9"  # connection refused
FAST = {"payment_timeout_sec": 0.3, "payment_retry_delays_sec": (0.05, 0.05)}
PAID = ("CONFIRMED", "PAID", "PAID", None, 0)
EXPIRED = ("EXPIRED", "PLATFORM_FAILURE", "EXPIRED_UNPAID")


def problem(r):
    assert r.headers["content-type"] == "application/problem+json", r.text
    return r.json()["code"]


async def success(e, order_id, payment=None):
    async with e.sessions.begin() as session:
        return await settle(session, uuid.UUID(order_id),
                            Payment(payment or uuid.uuid4(), "SUCCEEDED"), max_attempts=3)


async def uncertain(make, black_hole, seats=S[:1], **overrides):
    """Order in PAYMENT_UNCERTAIN with payment not answering."""
    e = await make(payment_url=black_hole, **FAST, **overrides)
    user, _, _, hold = await e.held(seats)
    r = await e.pay(user, hold)
    assert r.status_code == 202 and r.json()["status"] == "PAYMENT_UNCERTAIN"
    return e, user, hold, r.json()["order_id"]


# --- S1 -----------------------------------------------------------------------

async def test_s1_payment_approved(make, psp):
    e = await make()
    user, pass_id, people, hold = await e.held(S[:3], friends=2)
    r = await e.pay(user, hold)
    assert r.status_code == 200 and r.json()["status"] == "PAID"
    order = r.json()["order_id"]
    assert await e.status_of(hold) == PAID
    assert await e.seats("SOLD") == set(S[:3]) and not await e.seats("HELD")
    got = (await e.order(user, order)).json()
    assert got["status"] == "PAID" and len(got["ticket_ids"]) == 3 and "retry_after" not in got
    assert (await e.get(user, hold)).json()["order_id"] == order
    assert (await e.payment(order)).status == "SUCCEEDED"
    # One ticket per beneficiary, and the claims are kept (I2).
    for seat, person in zip(S[:3], people, strict=True):
        [t] = (await e.tickets(person, role="holder")).json()["items"]
        assert (t["seat_id"], t["holder_id"], t["payer_id"], t["status"]) == (
            seat, person, user, "ISSUED") and t["id"] in got["ticket_ids"]
    assert len((await e.tickets(user, role="buyer")).json()["items"]) == 3
    assert (await e.tickets(people[1], role="buyer")).json()["items"] == []
    assert len(await e.rows("SELECT 1 FROM claims WHERE event_id = :e")) == 3
    assert {d["holder_id"] for d in await e.outbox("ticket.issued")} == set(people)
    [closed] = await e.outbox("hold.closed")
    assert (closed["reason"], closed["counts_as_attempt"], closed["pass_id"]) == (
        "PAID", False, pass_id)
    await e.availability.flush()
    assert (await e.outbox("availability.changed"))[-1]["sold"] == 3


async def test_foreign_resource_404_and_different_event_422(make, psp):
    e = await make()
    user, _, people, hold = await e.held(S[:2], friends=1)
    stranger = uid()
    assert problem(await e.pay(stranger, hold)) == "not_found"
    assert problem(await e.pay(user, uid())) == "not_found"
    assert problem(await e.pay(user, hold, event=uid())) == "event_mismatch"
    r = await e.clients[0].post(f"/v1/holds/{hold}/checkout", json={"payment_method": METHOD},
                                headers=e.headers(user))
    assert r.status_code == 400 and problem(r) == "missing_header"
    assert problem(await e.pay(user, hold, method={"type": "cash", "token": "x"})) \
        == "validation_error"
    assert (await e.status_of(hold))[0] == "ACTIVE"
    order = (await e.pay(user, hold)).json()["order_id"]
    assert problem(await e.order(stranger, order)) == "not_found"
    assert problem(await e.order(people[1], order)) == "not_found"  # beneficiary, not buyer
    assert problem(await e.order(user, order, event=uid())) == "event_mismatch"
    ticket = (await e.tickets(people[1], role="holder")).json()["items"][0]["id"]
    c = e.clients[0]
    for who in (user, people[1]):  # payer and holder
        assert (await c.get(f"/v1/tickets/{ticket}", headers=e.headers(who))).status_code == 200
    assert problem(await c.get(f"/v1/tickets/{ticket}", headers=e.headers(stranger))) == "not_found"
    r = await c.get(f"/v1/tickets/{ticket}", headers=e.headers(user, event=uid()))
    assert problem(r) == "event_mismatch"


async def test_my_tickets_paginated(make, psp):
    e = await make()
    user, _, _, hold = await e.held(S[:5], friends=4)
    await e.pay(user, hold)
    seen, cursor = [], None
    while True:
        page = (await e.tickets(user, role="buyer", limit=2, **({"cursor": cursor} if cursor else {}))
                ).json()
        seen += [t["seat_id"] for t in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == S[:5]
    assert problem(await e.tickets(user, role="buyer", cursor="x")) == "validation_error"
    assert problem(await e.tickets(user, role="other")) == "validation_error"


# --- Idempotencia -------------------------------------------------------------

async def test_same_key_repeats_the_answer_and_does_not_charge_twice(make, psp):
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    key = uid()
    first = await e.pay(user, hold, key)
    again = await e.pay(user, hold, key)
    assert again.json() == first.json() and again.status_code == 200
    assert again.headers["idempotent-replayed"] == "true"
    assert "idempotent-replayed" not in first.headers
    r = await e.pay(user, hold, key, method={"type": "simulated_card", "token": "other"})
    assert problem(r) == "idempotency_key_reuse"
    # Another key on the same hold: the same order.
    assert (await e.pay(user, hold)).json() == first.json()


async def test_20_simultaneous_checkouts_create_one_order_and_one_ticket(make, psp):
    await psp(delay_min_ms=300, delay_max_ms=300)
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    key = uid()
    got = await asyncio.gather(*(e.pay(user, hold, key if i % 2 else uid()) for i in range(20)))
    assert {r.status_code for r in got} <= {200, 202, 503}
    assert len({r.json()["order_id"] for r in got if r.status_code < 300}) == 1
    assert await e.status_of(hold) == PAID
    assert len(await e.outbox("ticket.issued")) == 1
    assert (await e.pay(user, hold, key)).status_code in (200, 202)
    assert (await e.pay(user, hold)).status_code == 200


async def test_the_decline_is_repeated_too(make, psp):
    await psp(approval_rate=0)
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    key = uid()
    first, again = await e.pay(user, hold, key), await e.pay(user, hold, key)
    assert first.status_code == again.status_code == 402
    assert again.headers["idempotent-replayed"] == "true"
    assert again.json()["attempts_left"] == first.json()["attempts_left"] == 2
    assert (await e.status_of(hold))[4] == 1


# --- S5 -----------------------------------------------------------------------

async def test_s5_three_declines_use_up_the_pass(make, psp):
    await psp(approval_rate=0)
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    for n in (1, 2, 3):
        hold = (await e.hold(user, pass_id, S[:1])).json()["id"]
        r = await e.pay(user, hold)
        assert r.status_code == 402 and problem(r) == "payment_declined"
        assert r.json()["attempts_left"] == 3 - n and "reason" not in r.json()
        assert await e.status_of(hold) == (
            "PAYMENT_DECLINED", "PAYMENT_DECLINED", "PAYMENT_FAILED", None, n)
        assert not await e.seats("HELD")
        order = (await e.order(user, await e.order_of(hold))).json()
        assert order["status"] == "PAYMENT_FAILED" and "ticket_ids" not in order
    assert problem(await e.hold(user, pass_id, S[:1])) == "attempts_exhausted"
    assert [(d["reason"], d["attempts"]) for d in await e.outbox("hold.closed")] == [
        ("PAYMENT_DECLINED", n) for n in (1, 2, 3)]
    assert await e.outbox("ticket.issued") == []


# --- Before charging --------------------------------------------------------------

async def test_expired_or_cancelled_hold(make, psp):
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    await e.expire(hold)
    assert problem(await e.pay(user, hold)) == "hold_expired"
    await e.sweeper.step()
    assert problem(await e.pay(user, hold)) == "hold_expired"
    user, _, _, hold = await e.held(S[:1])
    await e.cancel(user, hold)
    assert problem(await e.pay(user, hold)) == "hold_expired"
    assert await e.rows("SELECT 1 FROM orders WHERE event_id = :e") == []


async def test_what_is_held_can_be_paid_while_paused(make, psp):
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    await e.status("PAUSED")
    assert (await e.pay(user, hold)).status_code == 200


async def test_while_paying_it_is_neither_cancelled_nor_swept(make, black_hole):
    e, user, hold, order = await uncertain(make, black_hole)
    assert problem(await e.cancel(user, hold)) == "invalid_transition"
    await e.expire(hold)
    await e.sweeper.step()
    assert (await e.status_of(hold))[0] == "PAYING"
    assert await success(e, order)
    assert await e.status_of(hold) == PAID


async def test_the_payment_deadline_is_120_s(make, black_hole):
    e, user, hold, _ = await uncertain(make, black_hole)
    [(left,)] = await e.rows("SELECT extract(epoch FROM expires_at - clock_timestamp()) "
                             "FROM reservations WHERE id = :h", h=hold)
    assert 110 < left <= 120
    await e.expire(hold)
    await e.reconciler.expire()


async def test_race_between_checkout_cancellation_and_expiry(make, psp):
    e = await make()
    for _ in range(15):
        user, _, _, hold = await e.held(S[:1])

        async def expire(e=e, hold=hold):
            await e.expire(hold)
            await e.sweeper.step()

        await asyncio.gather(e.pay(user, hold), e.cancel(user, hold), expire())
        await e.sweeper.step()
        status = (await e.status_of(hold))[0]
        assert status in ("CONFIRMED", "CANCELLED", "EXPIRED")
        if status == "CONFIRMED":
            break


# --- I4 and I5: races of the confirmation -------------------------------------------

async def test_the_event_wins_and_the_synchronous_answer_says_paid(make, black_hole):
    """payment.completed arrives while the synchronous call still has no answer."""
    e = await make(payment_url=black_hole, payment_timeout_sec=0.8, payment_retry_delays_sec=())
    user, _, _, hold = await e.held(S[:1])
    paying = asyncio.create_task(e.pay(user, hold))
    while (await e.status_of(hold))[2] is None:
        await asyncio.sleep(0.02)
    assert (await e.order(user, await e.order_of(hold))).json()["status"] == "PENDING_PAYMENT"
    await e.completed(await e.order_of(hold))
    assert await e.status_of(hold) == PAID
    r = await paying
    assert r.status_code == 200 and r.json()["status"] == "PAID"
    assert len(await e.outbox("ticket.issued")) == 1


async def test_simultaneous_confirmations_issue_one_ticket(make, black_hole):
    e, _, hold, order = await uncertain(make, black_hole)
    payment = uuid.uuid4()
    got = await asyncio.gather(*(success(e, order, payment) for _ in range(5)),
                               *(e.completed(order, payment=str(payment)) for _ in range(5)))
    assert sum(1 for r in got[:5] if r) <= 1
    assert await e.status_of(hold) == PAID
    assert len(await e.outbox("ticket.issued")) == len(await e.outbox("hold.closed")) == 1


async def test_the_same_message_twice_is_dropped(make, black_hole):
    e, _, hold, order = await uncertain(make, black_hole)
    message = uuid.uuid4()
    assert await e.completed(order, message=message)
    assert not await e.completed(order, message=message)
    assert await e.status_of(hold) == PAID


async def test_success_against_expiry_one_wins_and_the_other_compensates(make, black_hole):
    e = await make(payment_url=black_hole, payment_timeout_sec=0.05, payment_retry_delays_sec=(),
                   breaker_failures=1000)
    seen = Counter()
    for i in range(20):
        user, _, _, hold = await e.held(S[i:i + 1])
        order = (await e.pay(user, hold)).json()["order_id"]
        await e.expire(hold)
        steps = [success(e, order), e.reconciler.expire()]
        await asyncio.gather(*(steps if i % 2 else steps[::-1]))
        await e.reconciler.expire()  # in case the sweep skipped the locked row
        status = await e.status_of(hold)
        assert status in (PAID, (*EXPIRED, "REQUESTED", 0))
        seen[status[0]] += 1
        # Invented payments: nobody may ask the real payment for their refund.
        await e.rows("UPDATE orders SET refund_status = 'DONE' WHERE refund_status = 'REQUESTED'")
    print(seen)


async def test_failure_against_late_success(make, black_hole):
    e, _, hold, order = await uncertain(make, black_hole)
    await e.completed(order, "FAILED", "declined")
    await e.completed(order, "FAILED", "declined")
    assert (await e.status_of(hold))[4] == 1  # a single attempt
    await e.completed(order)
    assert (await e.status_of(hold)) == (
        "PAYMENT_DECLINED", "PAYMENT_DECLINED", "PAYMENT_FAILED", "REQUESTED", 1)
    await e.rows("UPDATE orders SET refund_status = 'DONE' WHERE id = :o", o=order)


async def test_if_the_confirmation_fails_no_success_is_shown(make, psp):
    """The charge succeeds but the transaction cannot commit (lock_timeout): 202, not 200."""
    await psp(delay_min_ms=400, delay_max_ms=400)
    e = await make()
    user, pass_id, _, hold = await e.held(S[:1])
    key = uid()
    paying = asyncio.create_task(e.pay(user, hold, key))
    while (await e.status_of(hold))[2] is None:
        await asyncio.sleep(0.02)
    async with e.sessions.begin() as session:
        await session.execute(text("SELECT 1 FROM admissions WHERE pass_id = :p FOR UPDATE"),
                              {"p": pass_id})
        r = await paying
    assert r.status_code == 202 and r.json()["status"] == "PAYMENT_UNCERTAIN"
    order = r.json()["order_id"]
    assert (await e.payment(order)).status == "SUCCEEDED"
    assert (await e.order(user, order)).json()["status"] == "PENDING_PAYMENT"
    await e.due(order)
    await e.reconciler.check()
    assert await e.status_of(hold) == PAID
    r = await e.pay(user, hold, key)  # the original request left no answer: current state
    assert r.status_code == 200 and r.headers["idempotent-replayed"] == "true"


async def test_unknown_order_and_invalid_body(make):
    e = await make()
    assert await e.completed(uid())  # from another stack: recorded and nothing else
    for data in ({}, {"payment_id": "x", "order_id": "y", "status": "SUCCEEDED",
                      "failure_code": None},
                 {"payment_id": uid(), "order_id": uid(), "status": "PENDING",
                  "failure_code": None}):
        async with e.sessions() as session:
            with pytest.raises(PermanentError):
                await make_handlers(3)["payment.completed"](
                    session, Envelope(type="payment.completed", producer="p", data=data))


# --- S2 -----------------------------------------------------------------------

async def test_s2_slow_psp_stays_uncertain_and_the_reconciler_pays_it(make, psp):
    await psp(mode="slow", delay_min_ms=1500, delay_max_ms=1500)
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    start = time.monotonic()
    r = await e.pay(user, hold)
    assert time.monotonic() - start < 5
    assert r.status_code == 202 and r.json()["retry_after"] == 5
    assert datetime.fromisoformat(r.json()["hold_expires_at"])
    order = r.json()["order_id"]
    got = (await e.order(user, order)).json()
    assert got["status"] == "PAYMENT_UNCERTAIN" and got["retry_after"] == 5
    assert "ticket_ids" not in got and await e.seats("HELD") == {S[0]}
    await e.due(order)
    await e.reconciler.check()
    if (await e.payment(order)).status == "PENDING":
        assert (await e.order(user, order)).json()["status"] == "PAYMENT_UNCERTAIN"
    while (await e.payment(order)).status == "PENDING":
        await asyncio.sleep(0.2)
    await e.due(order)
    await e.reconciler.check()
    assert await e.status_of(hold) == PAID


async def test_s2_slow_psp_and_decline_counts_as_an_attempt(make, psp):
    await psp(mode="slow", delay_min_ms=1500, delay_max_ms=1500, approval_rate=0)
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    order = (await e.pay(user, hold)).json()["order_id"]
    while (await e.payment(order)).status == "PENDING":
        await asyncio.sleep(0.2)
    await e.due(order)
    await e.reconciler.check()
    assert await e.status_of(hold) == (
        "PAYMENT_DECLINED", "PAYMENT_DECLINED", "PAYMENT_FAILED", None, 1)


async def test_s2_late_success_through_rabbitmq_is_refunded(make, psp):
    """The deadline passes, payment.completed arrives through the real broker and payment refunds."""
    await psp(mode="slow", delay_min_ms=3000, delay_max_ms=3000)
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    order = (await e.pay(user, hold)).json()["order_id"]
    await e.expire(hold)
    await e.reconciler.expire()
    assert await e.status_of(hold) == (*EXPIRED, None, 0)  # R10: it does not count
    assert not await e.seats("HELD")
    [closed] = await e.outbox("hold.closed")
    assert (closed["reason"], closed["counts_as_attempt"]) == ("PLATFORM_FAILURE", False)
    assert (await e.order(user, order)).json()["status"] == "EXPIRED_UNPAID"
    assert problem(await e.pay(user, hold)) == "hold_expired"
    consumer = asyncio.create_task(Consumer(
        os.environ["TEST_AMQP_URL"], QUEUE, SqlProcessor(QUEUE, e.sessions),
        make_handlers(3)).run())
    try:
        deadline = time.monotonic() + 15
        while (await e.status_of(hold))[3] is None:
            assert time.monotonic() < deadline, "payment.completed did not arrive"
            await asyncio.sleep(0.1)
    finally:
        consumer.cancel()
    assert (await e.payment(order)).status == "SUCCEEDED"
    await asyncio.gather(e.reconciler.refund(), e.reconciler.refund())
    assert (await e.payment(order)).status == "REFUNDED"
    assert await e.status_of(hold) == (*EXPIRED, "DONE", 0)
    await e.completed(order, payment=str((await e.payment(order)).id))  # again: nothing
    assert await e.status_of(hold) == (*EXPIRED, "DONE", 0)
    assert await e.outbox("ticket.issued") == []


async def test_the_refund_is_retried_if_payment_does_not_answer(make, psp):
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    e2 = await make(payment_url=DEAD, payment_retry_delays_sec=())
    order = (await e.pay(user, hold, client=e2.clients[0])).json()["order_id"]
    await e.expire(hold)
    await e.reconciler.expire()
    real = await e.payments.charge(uuid.UUID(order), 1000, METHOD)  # the charge arrived late
    await e.completed(order, payment=str(real.id))
    down = e.reconciler
    down.client = type(e.payments)(e.settings.model_copy(update={"payment_url": DEAD}))
    await down.refund()
    await down.client.close()
    assert (await e.status_of(hold))[3] == "REQUESTED"
    assert await e.reconciler.refund() == 0  # waits before retrying
    await e.rows("UPDATE orders SET refund_next_at = clock_timestamp() WHERE id = :o", o=order)
    await e.reconciler.refund()
    assert (await e.status_of(hold))[3] == "DONE"
    assert (await e.payment(order)).status == "REFUNDED"


async def test_payment_down_no_charge_exists_and_no_attempt_counts(make, psp):
    e = await make(payment_url=DEAD, payment_retry_delays_sec=(0.01, 0.01))
    user, pass_id, _, hold = await e.held(S[:1])
    r = await e.pay(user, hold)
    assert r.status_code == 202
    order = r.json()["order_id"]
    assert await e.reconciler.check() == 0  # the first query is after 10 s
    await e.due(order)
    await e.reconciler.check()  # payment answers 404
    assert await e.status_of(hold) == (
        "PAYMENT_DECLINED", "PLATFORM_FAILURE", "PAYMENT_FAILED", None, 0)
    assert (await e.order(user, order)).json()["status"] == "PAYMENT_FAILED"
    assert (await e.hold(user, pass_id, S[:1])).json()["attempts_left"] == 3


@pytest.mark.parametrize("via", ["reconciler", "event"])
@pytest.mark.parametrize("code,attempts", [("declined", 1), ("psp_timeout", 0)])
async def test_imp19_only_declined_counts_as_an_attempt(make, psp, via, code, attempts):
    """The failure_code comes from the real payment-service; the synchronous answer was lost."""
    e = await make(payment_url=DEAD, payment_retry_delays_sec=())
    user, _, _, hold = await e.held(S[:1])
    order = (await e.pay(user, hold)).json()["order_id"]
    await psp(**({"approval_rate": 0} if code == "declined" else {"mode": "down"}))
    real = await e.payments.charge(uuid.UUID(order), 1000, METHOD)
    assert (real.status, real.failure_code) == ("FAILED", code)
    if via == "event":
        await e.completed(order, "FAILED", code, payment=str(real.id))
    else:
        await e.due(order)
        await e.reconciler.check()
    reason = "PAYMENT_DECLINED" if attempts else "PLATFORM_FAILURE"
    assert await e.status_of(hold) == (
        "PAYMENT_DECLINED", reason, "PAYMENT_FAILED", None, attempts)
    [closed] = await e.outbox("hold.closed")
    assert (closed["counts_as_attempt"], closed["attempts"]) == (bool(attempts), attempts)


async def test_orphan_order_of_a_dead_instance(make, psp):
    """Charge made, instance dead before recording it: the order stays PENDING_PAYMENT."""
    e = await make(payment_url=DEAD, payment_retry_delays_sec=())
    user, _, _, hold = await e.held(S[:1])
    order = (await e.pay(user, hold)).json()["order_id"]
    await e.payments.charge(uuid.UUID(order), 1000, METHOD)
    await e.rows("UPDATE orders SET status = 'PENDING_PAYMENT', uncertain_at = NULL "
                 "WHERE id = :o", o=order)
    await e.due(order)
    got = await asyncio.gather(e.reconciler.check(), e.reconciler.check())
    assert sum(got) == 1  # a single instance takes it
    assert await e.status_of(hold) == PAID


async def test_psp_down_frees_without_counting_an_attempt(make, psp):
    await psp(mode="down")
    e = await make()
    user, _, _, hold = await e.held(S[:1])
    r = await e.pay(user, hold)
    assert r.status_code == 402 and problem(r) == "payment_declined"
    assert r.json()["reason"] == "platform_failure" and r.json()["attempts_left"] == 3
    assert await e.status_of(hold) == (
        "PAYMENT_DECLINED", "PLATFORM_FAILURE", "PAYMENT_FAILED", None, 0)
    assert not await e.seats("HELD")


async def test_event_cancelled_during_the_payment(make, psp, black_hole):
    e, user, hold, order = await uncertain(make, black_hole)
    await e.status("CANCELLED")
    await e.sweeper.step()
    assert await e.status_of(hold) == ("CANCELLED", "EVENT_CANCELLED", "EXPIRED_UNPAID", None, 0)
    await e.completed(order)
    assert (await e.status_of(hold))[3] == "REQUESTED"
    await e.rows("UPDATE orders SET refund_status = 'DONE' WHERE id = :o", o=order)


# --- Circuit breaker ----------------------------------------------------------------

async def test_the_breaker_opens_answers_at_once_and_keeps_the_hold(make, psp):
    e = await make(payment_url=DEAD, payment_retry_delays_sec=(), breaker_open_sec=0.6)
    one = e.clients[0]  # each instance has its own breaker
    holds = []
    for i in range(6):
        user, _, _, hold = await e.held(S[i:i + 1])
        holds.append((user, hold))
    for user, hold in holds[:5]:
        assert (await e.pay(user, hold, client=one)).status_code == 202
    user, hold = holds[5]
    key, start = uid(), time.monotonic()
    r = await e.pay(user, hold, key, client=one)
    assert r.status_code == 503 and problem(r) == "payment_unavailable"
    assert int(r.headers["retry-after"]) >= 1 and time.monotonic() - start < 0.5
    assert (await e.status_of(hold))[:3] == ("ACTIVE", None, None)
    # After the wait, the probe: still down, so it opens again. The same key is evaluated again (IMP-15).
    await asyncio.sleep(0.7)
    assert (await e.pay(user, hold, key, client=one)).status_code == 202
    user, _, _, hold2 = await e.held(S[6:7])
    assert problem(await e.pay(user, hold2, client=one)) == "payment_unavailable"
    for _, hold in holds:
        await e.expire(hold)
    await e.reconciler.expire()


async def test_the_probe_closes_the_breaker_and_a_decline_is_not_a_failure(make, psp):
    e = await make(breaker_failures=2, breaker_open_sec=0.5)
    one = e.clients[0]
    await psp(mode="down")
    for i in range(2):
        user, _, _, hold = await e.held(S[i:i + 1])
        await e.pay(user, hold, client=one)
    user, _, _, hold = await e.held(S[:1])
    assert problem(await e.pay(user, hold, client=one)) == "payment_unavailable"
    await psp(mode="normal", approval_rate=0, delay_min_ms=0, delay_max_ms=0)
    await asyncio.sleep(0.6)
    assert (await e.pay(user, hold, client=one)).status_code == 402  # probe: a decline is an answer
    for i in range(4):
        user, _, _, hold = await e.held(S[:1])
        assert (await e.pay(user, hold, client=one)).status_code == 402
    await psp(approval_rate=1)
    user, _, _, hold = await e.held(S[:1])
    assert (await e.pay(user, hold, client=one)).status_code == 200


async def test_a_validation_error_does_not_use_the_probe(make, psp):
    e = await make(breaker_failures=1, breaker_open_sec=0.3)
    one = e.clients[0]
    await psp(mode="down")
    user, _, _, hold = await e.held(S[:1])
    await e.pay(user, hold, client=one)
    await psp(mode="normal", approval_rate=1)
    await asyncio.sleep(0.4)
    assert problem(await e.pay(uid(), uid(), client=one)) == "not_found"
    user, _, _, hold = await e.held(S[:1])
    assert (await e.pay(user, hold, client=one)).status_code == 200
