"""event.prices_changed (UC18, R14): new holds pay the new price, what is held or sold keeps its own."""
import uuid

import pytest

from app.handlers import make_handlers
from conftest import uid, z
from test_checkout import S
from test_messages import at
from test_ticket_cancel import cancel, paid
from ticketguard_common.messaging.consumer import PermanentError
from ticketguard_common.messaging.envelope import Envelope


async def reprice(e, when=0, **prices):
    await e.consume("event.prices_changed", {
        "event_id": e.id, "changed_at": z(at(when)),
        "zones": [{"zone_id": zone, "price": {"amount_minor": p, "currency": "MXN"}}
                  for zone, p in prices.items()]}, at=at(when))


async def prices(e):
    return dict(await e.rows("SELECT DISTINCT zone_id, price_minor FROM seats WHERE event_id = :e"))


async def test_new_holds_pay_the_new_price_and_existing_ones_keep_theirs(make, psp):
    await psp()
    e = await make()
    before, _, _, old = await e.held(S[:2], friends=1)
    await reprice(e, Z1=1500)
    after, _, _, new = await e.held(S[2:3])
    assert (await e.get(before, old)).json()["total"]["amount_minor"] == 2000
    assert (await e.get(after, new)).json()["total"]["amount_minor"] == 1500
    order = (await e.pay(before, old)).json()["order_id"]
    assert (await e.order(before, order)).json()["total"]["amount_minor"] == 2000


async def test_the_refund_is_the_price_paid_not_the_current_one(make, psp):
    e, payer, _, _, tickets = await paid(make, psp, seats=S[:1], friends=0)
    await reprice(e, Z1=9900)
    r = await cancel(e, payer, tickets[payer][0])
    assert r.json()["refund"]["amount_minor"] == 1000
    assert [m["refund_amount_minor"] for m in await e.outbox("ticket.cancelled")] == [1000]


async def test_an_older_change_does_not_overwrite_a_newer_one(make):
    e = await make(selling=False)
    await e.publish(zones=2)
    await reprice(e, 20, Z1=1500)
    await reprice(e, 10, Z1=1200, Z2=700)
    assert await prices(e) == {"Z1": 1500, "Z2": 700}


async def test_unknown_zones_are_ignored(make):
    """A zone with every seat blocked is priced in catalog but never published."""
    e = await make()
    await reprice(e, Z1=1100, BLOCKED=1)
    assert await prices(e) == {"Z1": 1100}


async def test_ahead_of_published_is_retried_and_invalid_goes_to_the_dlq(make):
    e = await make(selling=False)
    with pytest.raises(RuntimeError):
        await reprice(e, Z1=1100)
    await e.publish()
    await reprice(e, Z1=1100)
    assert await prices(e) == {"Z1": 1100}
    bad = Envelope(event_id=uuid.uuid4(), type="event.prices_changed", producer="p",
                   data={"event_id": uid(), "zones": []})
    async with e.sessions() as session:
        with pytest.raises(PermanentError):
            await make_handlers(3)["event.prices_changed"](session, bad)
