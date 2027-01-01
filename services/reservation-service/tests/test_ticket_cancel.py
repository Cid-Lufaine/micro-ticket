"""Ticket cancellation by its holder (UC14, R12) against PostgreSQL and the real payment-service."""
import asyncio
import uuid

from test_checkout import PAID, S, problem


async def paid(make, psp, seats=S[:2], friends=1):
    await psp()
    e = await make()
    user, _, people, hold = await e.held(seats, friends=friends)
    assert (await e.pay(user, hold)).status_code == 200
    assert await e.status_of(hold) == PAID
    rows = await e.rows("SELECT id, holder_id, seat_id FROM tickets WHERE event_id = :e ORDER BY seat_id")
    return e, user, people, hold, {str(h): (str(t), s) for t, h, s in rows}


async def cancel(e, user, ticket_id, **kwargs):
    return await next(e._next).post(f"/v1/tickets/{ticket_id}/cancel", headers=e.headers(user, **kwargs))


async def test_holder_cancels_seat_goes_back_and_refund_is_announced(make, psp):
    e, payer, people, hold, tickets = await paid(make, psp)
    friend = next(p for p in people if p != payer)
    ticket_id, seat = tickets[friend]

    # The payer can see it but not cancel it; a stranger does not even see it; header must match.
    assert (await cancel(e, payer, ticket_id)).status_code == 403
    assert problem(await cancel(e, payer, ticket_id)) == "not_ticket_holder"
    assert (await cancel(e, str(uuid.uuid4()), ticket_id)).status_code == 404
    assert (await cancel(e, friend, ticket_id, event=str(uuid.uuid4()))).status_code == 422

    r = await cancel(e, friend, ticket_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "CANCELLED" and body["cancellation_reason"] == "HOLDER_CANCELLED"
    assert body["refund"] == {"amount_minor": 1000, "currency": "MXN"} and body["cancelled_at"]
    assert seat in await e.seats("FREE")
    assert await e.status_of(hold) == PAID  # the sale happened; only this ticket is undone

    [message] = await e.outbox("ticket.cancelled")
    assert message["ticket_id"] == ticket_id and message["reason"] == "HOLDER_CANCELLED"
    assert message["refund_amount_minor"] == 1000 and message["payer_id"] == payer
    assert await e.rows("SELECT 1 FROM availability_changes WHERE event_id = :e")

    # Repeating answers the same ticket and announces nothing new.
    again = await cancel(e, friend, ticket_id)
    assert again.status_code == 200 and again.json() == body
    assert len(await e.outbox("ticket.cancelled")) == 1
    listed = (await e.tickets(friend, role="holder")).json()["items"]
    assert [t["status"] for t in listed] == ["CANCELLED"]


async def test_the_freed_seat_and_the_holder_can_be_sold_again(make, psp):
    e, payer, people, _, tickets = await paid(make, psp, seats=S[:1], friends=0)
    ticket_id, seat = tickets[payer]
    assert (await cancel(e, payer, ticket_id)).status_code == 200
    # Another buyer takes the same seat for the same person who cancelled (their claim was released).
    [(buyer, pass_id, _)] = await e.buyers(1)
    await e.befriend(buyer, payer)
    r = await e.hold(buyer, pass_id, [seat], [payer])
    assert r.status_code == 201, r.text
    assert (await e.pay(buyer, r.json()["id"])).status_code == 200


async def test_r12_window_closed(make, psp):
    e, payer, _, _, tickets = await paid(make, psp, seats=S[:1], friends=0)
    await e.rows("UPDATE events SET starts_at = clock_timestamp() + interval '47 hours' WHERE event_id = :e")
    r = await cancel(e, payer, tickets[payer][0])
    assert r.status_code == 409 and problem(r) == "cancellation_window_closed"
    await e.rows("UPDATE events SET cancellation_window_hours = 24 WHERE event_id = :e")
    assert (await cancel(e, payer, tickets[payer][0])).status_code == 200


async def test_simultaneous_cancels_free_the_seat_once(make, psp):
    e, payer, _, _, tickets = await paid(make, psp, seats=S[:1], friends=0)
    got = await asyncio.gather(*(cancel(e, payer, tickets[payer][0]) for _ in range(10)))
    assert {r.status_code for r in got} == {200}
    assert len(await e.outbox("ticket.cancelled")) == 1


async def test_buyer_who_cancels_all_tickets_can_buy_again(make, psp):
    e, payer, people, _, tickets = await paid(make, psp, seats=S[:2], friends=1)
    friend = next(p for p in people if p != payer)
    # While any ticket is active, buyer cannot make a second purchase.
    r = await next(e._next).get(f"/v1/beneficiaries/{e.id}", headers=e.headers(payer))
    assert r.json()["can_buy"] is False

    # Cancelling only the friend's ticket still leaves payer's ticket active: still blocked.
    assert (await cancel(e, friend, tickets[friend][0])).status_code == 200
    r = await next(e._next).get(f"/v1/beneficiaries/{e.id}", headers=e.headers(payer))
    assert r.json()["can_buy"] is False

    # Cancelling payer's own ticket too: 0 active tickets remain -> payer can hold and buy again!
    assert (await cancel(e, payer, tickets[payer][0])).status_code == 200
    r = await next(e._next).get(f"/v1/beneficiaries/{e.id}", headers=e.headers(payer))
    assert r.json()["can_buy"] is True
    new_pass = await e.admit(payer)
    again = await e.hold(payer, new_pass, S[2:3], [payer])
    assert again.status_code == 201, again.text
    assert (await e.pay(payer, again.json()["id"])).status_code == 200
