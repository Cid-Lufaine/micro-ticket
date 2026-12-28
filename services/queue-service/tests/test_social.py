"""Avisos de la fila (IMP-48): amigos en fase de compra, ticket recibido y compra hecha. Redis real."""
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

    async def send(self, kind, at=None, producer="prueba", **data):
        envelope = Envelope(type=kind, producer=producer, data=data,
                            **({"occurred_at": at} if at else {}))
        return await self.processor.process(envelope, self.handlers[kind])

    async def friends(self, a, b, days=30, kind="created", at=None):
        since = datetime.now(UTC) - timedelta(days=days)
        return await self.send(f"friendship.{kind}", at=at, user_id=a, friend_id=b, since=z(since))

    async def ticket(self, holder, payer, seat="Z1-R01-S01"):
        return await self.send("ticket.issued", event_id=self.q.event, ticket_id=str(uuid.uuid4()),
                               holder_id=holder, payer_id=payer, seat_id=seat)


async def view(q, user, entry):
    return await q.store.get(q.event, user, entry.fields["entry_id"])


async def test_amigo_en_fase_de_compra_solo_si_la_amistad_cuenta(make):
    q = make(admission_cap_active_passes=2)
    bus = Bus(q)
    await q.selling()
    ana, bruno, nueva, otro = (str(uuid.uuid4()) for _ in range(4))
    await bus.friends(ana, bruno)
    await bus.friends(nueva, bruno, days=0)  # menos de 24 h antes de la venta (R4)
    await bus.friends(otro, ana)
    for user in (ana, nueva):
        await q.join(user)
    # Ana y Nueva pasan directo (fila vacía); con el tope lleno, Bruno y Otro esperan.
    _, _, waiting = await q.join(bruno)
    _, _, alone = await q.join(otro)
    assert waiting.status == "WAITING"
    assert (await view(q, bruno, waiting)).social.friends_admitted == [ana]
    assert (await view(q, otro, alone)).social.friends_admitted == [ana]
    await q.store.leave(q.event, ana, (await q.entry(ana))["entry_id"])
    assert (await view(q, bruno, waiting)).social.friends_admitted == []  # ya no está comprando


async def test_baja_de_amistad_y_mensajes_desordenados_o_repetidos(make):
    q = make(admission_cap_active_passes=1)
    bus = Bus(q)
    await q.selling()
    ana, bruno = str(uuid.uuid4()), str(uuid.uuid4())
    now = datetime.now(UTC)
    created = Envelope(type="friendship.created", producer="p", occurred_at=now, data={
        "user_id": ana, "friend_id": bruno, "since": z(now - timedelta(days=30))})
    assert await bus.processor.process(created, bus.handlers[created.type])
    assert not await bus.processor.process(created, bus.handlers[created.type])  # duplicado
    await bus.friends(bruno, ana, kind="removed", at=now + timedelta(seconds=1))
    await bus.friends(ana, bruno, at=now - timedelta(seconds=5))  # alta atrasada: no revive
    assert await q.redis.zcard(f"q:friends:{ana}") == 0
    await q.join(ana)
    _, _, entry = await q.join(bruno)
    assert (await view(q, bruno, entry)).social.friends_admitted == []


async def test_ticket_recibido_y_compra_hecha(make):
    q = make(admission_cap_active_passes=1)  # Ana ocupa el único pase: Bruno espera
    bus = Bus(q)
    await q.selling()
    ana, bruno = str(uuid.uuid4()), str(uuid.uuid4())
    await q.join(ana)
    _, _, entry = await q.join(bruno)
    await bus.ticket(bruno, ana, "Z1-R05-S12")
    await bus.ticket(ana, ana, "Z1-R05-S13")
    social = (await view(q, bruno, entry)).social
    assert social.holder_ticket["seat_id"] == "Z1-R05-S12" and social.holder_ticket["payer_id"] == ana
    assert not social.purchased  # Bruno no compró: puede hacer su propia compra para otros amigos
    mine = await q.store.get(q.event, ana, (await q.entry(ana))["entry_id"])
    assert mine.social.purchased and mine.social.holder_ticket["payer_id"] == ana


async def test_campos_en_la_respuesta_http(make):
    q = make(admission_cap_active_passes=1)
    bus = Bus(q)
    await q.selling()
    ana, bruno = str(uuid.uuid4()), str(uuid.uuid4())
    await bus.friends(ana, bruno)
    url = f"/v1/queues/{q.event}/entries"
    async with client(q.store) as http:
        await http.post(url, headers=auth(ana))
        joined = (await http.post(url, headers=auth(bruno))).json()
        assert "friends_admitted" not in joined  # solo en GET
        mine = f"{url}/{joined['entry_id']}"
        body = (await http.get(mine, headers=auth(bruno))).json()
        assert body["friends_admitted"] == [ana] and "holder_ticket" not in body and "has_purchased" not in body
        await bus.ticket(bruno, ana)
        body = (await http.get(mine, headers=auth(bruno))).json()
        assert body["holder_ticket"]["payer_id"] == ana and body["status"] == "WAITING"
