"""Cancelling an event (UC19, R15): its sold tickets are cancelled and every refund announced."""
import asyncio

from app import sweeper
from test_checkout import S
from test_ticket_cancel import cancel, paid


async def test_every_sold_ticket_is_cancelled_and_refunded(make, psp):
    e, payer, _, hold, tickets = await paid(make, psp, seats=S[:3], friends=2)
    assert await e.sweeper.cancel_sold() == 0  # on sale: nothing to do
    await e.status("CANCELLED")
    await e.sweeper.cancel_sold()

    assert not await e.seats("SOLD")
    messages = await e.outbox("ticket.cancelled")
    assert {m["ticket_id"] for m in messages} == {t for t, _ in tickets.values()}
    assert {(m["reason"], m["refund_amount_minor"], m["payer_id"]) for m in messages} == {
        ("EVENT_CANCELLED", 1000, payer)}
    listed = (await e.tickets(payer, role="buyer")).json()["items"]
    assert {(t["status"], t["cancellation_reason"]) for t in listed} == {("CANCELLED", "EVENT_CANCELLED")}

    # Another pass, and the holder cancelling afterwards, announce nothing new.
    await e.sweeper.cancel_sold()
    assert (await cancel(e, payer, tickets[payer][0])).json()["cancellation_reason"] == "EVENT_CANCELLED"
    assert len(await e.outbox("ticket.cancelled")) == 3


async def test_a_ticket_already_cancelled_by_its_holder_is_refunded_once(make, psp):
    e, payer, _, _, tickets = await paid(make, psp, seats=S[:2], friends=1)
    assert (await cancel(e, payer, tickets[payer][0])).status_code == 200
    await e.status("CANCELLED")
    await e.sweeper.cancel_sold()
    assert sorted(m["reason"] for m in await e.outbox("ticket.cancelled")) == [
        "EVENT_CANCELLED", "HOLDER_CANCELLED"]


async def test_two_instances_sweeping_in_batches_cancel_each_ticket_once(make, psp, monkeypatch):
    monkeypatch.setattr(sweeper, "BATCH", 2)
    e, _, _, _, tickets = await paid(make, psp, seats=S[:6], friends=5)
    await e.status("CANCELLED")
    for _ in range(5):
        await asyncio.gather(e.sweeper.cancel_sold(), e.sweeper.cancel_sold())
    messages = await e.outbox("ticket.cancelled")
    assert len(messages) == 6 and {m["ticket_id"] for m in messages} == {t for t, _ in tickets.values()}
