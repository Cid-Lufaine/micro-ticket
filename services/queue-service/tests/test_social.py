"""Notices of the queue (IMP-48): friends in the buying phase, ticket received and purchase made. Real Redis."""
import uuid
from datetime import UTC, datetime, timedelta

from app.handlers import make_handlers
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.redis_stream import RedisProcessor
from test_api import auth, client


def z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class Bus:
    def __init__(self, q):
        self.q, self.handlers = q, make_handlers(q.store)
        self.processor = RedisProcessor("c", q.redis)

    async def send(self, kind, at=None, producer="test", **data):
        envelope = Envelope(type=kind, producer=producer, data=data,
                            **({"occurred_at": at} if at else {}))
        return await self.processor.process(envelope, self.handlers[kind])

    async def friends(self, a, b, days=30, kind="created", at=None):
        since = datetime.now(UTC) - timedelta(days=days)
        return await self.send(f"friendship.{kind}", at=at, user_id=a, friend_id=b, since=z(since))

    async def ticket(self, holder, payer, seat="Z1-R01-S01", ticket_id=None):
        tid = ticket_id or str(uuid.uuid4())
        await self.send("ticket.issued", event_id=self.q.event, ticket_id=tid,
                        holder_id=holder, payer_id=payer, seat_id=seat)
        return tid

    async def cancel_ticket(self, holder, payer, ticket_id, seat="Z1-R01-S01"):
        return await self.send("ticket.cancelled", event_id=self.q.event, ticket_id=ticket_id,
                               holder_id=holder, payer_id=payer, seat_id=seat,
                               reason="HOLDER_CANCELLED", refund_amount_minor=1000, currency="MXN")


async def view(q, user, entry):
    return await q.store.get(q.event, user, entry.fields["entry_id"])


async def test_friend_in_the_buying_phase_only_if_the_friendship_counts(make):
    q = make(admission_cap_active_passes=2)
    bus = Bus(q)
    await q.selling()
    ana, bruno, recent, other = (str(uuid.uuid4()) for _ in range(4))
    await bus.friends(ana, bruno)
    await bus.friends(recent, bruno, days=0)  # less than 24 h before the sale (R4)
    await bus.friends(other, ana)
    for user in (ana, recent):
        await q.join(user)
    # Ana and Recent go straight in (empty queue); with the cap full, Bruno and Other wait.
    _, _, waiting = await q.join(bruno)
    _, _, alone = await q.join(other)
    assert waiting.status == "WAITING"
    assert (await view(q, bruno, waiting)).social.friends_admitted == [ana]
    assert (await view(q, other, alone)).social.friends_admitted == [ana]
    await q.store.leave(q.event, ana, (await q.entry(ana))["entry_id"])
    assert (await view(q, bruno, waiting)).social.friends_admitted == []  # no longer buying


async def test_friendship_removed_and_messages_out_of_order_or_repeated(make):
    q = make(admission_cap_active_passes=1)
    bus = Bus(q)
    await q.selling()
    ana, bruno = str(uuid.uuid4()), str(uuid.uuid4())
    now = datetime.now(UTC)
    created = Envelope(type="friendship.created", producer="p", occurred_at=now, data={
        "user_id": ana, "friend_id": bruno, "since": z(now - timedelta(days=30))})
    assert await bus.processor.process(created, bus.handlers[created.type])
    assert not await bus.processor.process(created, bus.handlers[created.type])  # duplicate
    await bus.friends(bruno, ana, kind="removed", at=now + timedelta(seconds=1))
    await bus.friends(ana, bruno, at=now - timedelta(seconds=5))  # late creation: does not revive it
    assert await q.redis.zcard(f"q:friends:{ana}") == 0
    await q.join(ana)
    _, _, entry = await q.join(bruno)
    assert (await view(q, bruno, entry)).social.friends_admitted == []


async def test_ticket_received_and_purchase_made(make):
    q = make(admission_cap_active_passes=1)  # Ana has the only pass: Bruno waits
    bus = Bus(q)
    await q.selling()
    ana, bruno = str(uuid.uuid4()), str(uuid.uuid4())
    await q.join(ana)
    _, _, entry = await q.join(bruno)
    await bus.ticket(bruno, ana, "Z1-R05-S12")
    await bus.ticket(ana, ana, "Z1-R05-S13")
    social = (await view(q, bruno, entry)).social
    assert social.holder_ticket["seat_id"] == "Z1-R05-S12" and social.holder_ticket["payer_id"] == ana
    assert not social.purchased  # Bruno did not buy: they can make their own purchase for other friends
    mine = await q.store.get(q.event, ana, (await q.entry(ana))["entry_id"])
    assert mine.social.purchased and mine.social.holder_ticket["payer_id"] == ana


async def test_fields_in_the_http_answer(make):
    q = make(admission_cap_active_passes=1)
    bus = Bus(q)
    await q.selling()
    ana, bruno = str(uuid.uuid4()), str(uuid.uuid4())
    await bus.friends(ana, bruno)
    url = f"/v1/queues/{q.event}/entries"
    async with client(q.store) as http:
        await http.post(url, headers=auth(ana))
        joined = (await http.post(url, headers=auth(bruno))).json()
        assert "friends_admitted" not in joined  # only in GET
        mine = f"{url}/{joined['entry_id']}"
        body = (await http.get(mine, headers=auth(bruno))).json()
        assert body["friends_admitted"] == [ana] and "holder_ticket" not in body and "has_purchased" not in body
        await bus.ticket(bruno, ana)
        body = (await http.get(mine, headers=auth(bruno))).json()
        assert body["holder_ticket"]["payer_id"] == ana and body["status"] == "WAITING"


async def test_buyer_leaves_queue_on_paid_and_cannot_rejoin(make):
    q = make(admission_cap_active_passes=1)
    bus = Bus(q)
    await q.selling()
    ana, bruno = str(uuid.uuid4()), str(uuid.uuid4())
    url = f"/v1/queues/{q.event}/entries"
    async with client(q.store) as http:
        a = (await http.post(url, headers=auth(ana))).json()
        assert a["status"] == "ADMITTED"
        b = (await http.post(url, headers=auth(bruno))).json()
        assert b["status"] == "WAITING"
        # Ana finishes paying: hold.closed(PAID) removes her from ADMITTED so Bruno can enter
        await q.hold(ana, a["admission_pass"], "closed", "PAID", 1)
        await bus.ticket(ana, ana)
        assert await q.redis.sismember(f"q:{q.event}:admitted", ana) == 0
        await q.tick()
        b_after = (await http.get(f"{url}/{b['entry_id']}", headers=auth(bruno))).json()
        assert b_after["status"] == "ADMITTED"
        # Ana cannot re-enter the queue and waste a slot after buying
        rejoin = await http.post(url, headers=auth(ana))
        assert rejoin.status_code == 409 and rejoin.json()["code"] == "already_has_ticket"


async def test_buyer_can_rejoin_queue_after_cancelling_all_tickets(make):
    q = make(admission_cap_active_passes=2)
    bus = Bus(q)
    await q.selling()
    ana, bruno = str(uuid.uuid4()), str(uuid.uuid4())
    url = f"/v1/queues/{q.event}/entries"
    async with client(q.store) as http:
        a = (await http.post(url, headers=auth(ana))).json()
        await q.hold(ana, a["admission_pass"], "closed", "PAID", 1)
        t_ana = await bus.ticket(ana, ana, "Z1-R01-S01")
        t_bruno = await bus.ticket(bruno, ana, "Z1-R01-S02")

        # While both or even 1 ticket remains active, Ana cannot rejoin.
        assert (await http.post(url, headers=auth(ana))).status_code == 409
        await bus.cancel_ticket(bruno, ana, t_bruno, "Z1-R01-S02")
        assert (await http.post(url, headers=auth(ana))).status_code == 409

        # Once Ana cancels her remaining ticket too, she can re-enter the queue!
        await bus.cancel_ticket(ana, ana, t_ana, "Z1-R01-S01")
        rejoin = await http.post(url, headers=auth(ana))
        assert rejoin.status_code == 202 and rejoin.json()["status"] == "ADMITTED"
