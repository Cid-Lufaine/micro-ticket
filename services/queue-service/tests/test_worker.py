"""Worker de admisión y manejadores contra Redis real."""
import asyncio
import uuid

import pytest

from app import metrics
from app.handlers import make_handlers
from app.store import LOCK_KEY
from app.topology import TYPES
from app.worker import AdmissionWorker
from ticketguard_common.messaging.consumer import PermanentError
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.redis_stream import RedisProcessor

DATE = "2026-01-01T00:00:00Z"


async def test_solo_un_worker_activo_y_relevo(make):
    q = make(admission_lock_ttl_sec=0.3)
    await q.publish()
    one, two = AdmissionWorker(q.store), AdmissionWorker(q.store)
    assert await one.step() and not await two.step()
    assert (await q.store.tick(two.token, q.event)) == ["LOST"]  # fencing dentro del script
    await asyncio.sleep(0.35)  # el primero se queda colgado
    assert await two.step() and not await one.step()
    assert await q.redis.get(LOCK_KEY) == two.token


async def test_bucle_respeta_tasa_con_dos_instancias_y_libera_el_lock(make):
    q = make(admission_rate_per_sec=20, admission_tick_sec=0.02)
    await q.publish()
    users = [(await q.join())[0] for _ in range(40)]
    await q.status("ON_SALE")
    tasks = [asyncio.create_task(AdmissionWorker(q.store).run()) for _ in range(2)]
    async with asyncio.timeout(10):
        while await q.active() < 40:
            await asyncio.sleep(0.05)
    times = [int((await q.entry(u))["admitted_at"]) for u in users]
    assert all(sum(s <= t < s + 1000 for t in times) <= 20 for s in times)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert not await q.redis.exists(LOCK_KEY)


async def test_metricas(make):
    q = make(admission_cap_active_passes=3)
    await q.publish()
    for _ in range(5):
        await q.join()
    await q.status("ON_SALE")
    worker = AdmissionWorker(q.store)
    await worker.step()

    def value(metric):
        return metric.labels(q.event)._value.get()

    assert [value(m) for m in (metrics.QUEUE_LENGTH, metrics.ADMITTED_USERS,
                               metrics.ADMISSION_RATE, metrics.ADMISSIONS)] == [2, 3, 3, 3]
    await q.status("CANCELLED")
    await worker.step()
    assert (q.event,) not in metrics.QUEUE_LENGTH._metrics


async def test_no_vence_pases_durante_el_margen_tras_arrancar(make):
    q = make(inactivity_limit_sec=0.05, inactivity_grace_sec=0.3)
    await q.selling()
    user, _, _ = await q.join()
    await asyncio.sleep(0.4)
    worker = AdmissionWorker(q.store)
    await worker.step()
    assert (await q.entry(user))["status"] == "ADMITTED"
    await asyncio.sleep(0.35)
    await worker.step()
    assert (await q.entry(user))["status"] == "EXPIRED"


def env(kind, **data):
    return Envelope(type=kind, producer="prueba", data=data)


async def test_manejadores_de_extremo_a_extremo(make):
    q = make()
    handlers, processor = make_handlers(q.store), RedisProcessor("c", q.redis)
    assert set(handlers) == set(TYPES)

    async def send(message):
        return await processor.process(message, handlers[message.type])

    published = env("event.published", event_id=q.event.upper(), sale_opens_at=DATE,
                    zones=[{"rows": [{"seats": [1, 2]}, {"seats": [3]}]}])
    assert await send(published) and not await send(published)
    assert (await q.redis.hgetall(q.key("meta")))["capacity"] == "3"
    await send(env("event.status_changed", event_id=q.event, status="ON_SALE", sale_opens_at=DATE))
    user, _, entry = await q.join()
    ids = {"event_id": q.event, "user_id": user, "pass_id": entry.fields["pass_id"]}
    await send(env("hold.created", **ids))
    assert (await q.entry(user))["first_hold_seen"] == "1"
    stale = env("hold.closed", **ids | {"pass_id": "x" * 22}, reason="PAID", attempts=0)
    assert await send(stale) and not await send(stale)  # D6: registrado y sin efecto
    assert (await q.entry(user))["status"] == "ADMITTED"
    await send(env("hold.closed", **ids, reason="PAID", attempts=0))
    assert (await q.entry(user))["status"] == "DONE"


async def test_queue_opens_at_fija_la_apertura_de_la_fila(make):
    q = make(queue_opens_before_sale_min=15)
    handlers, processor = make_handlers(q.store), RedisProcessor("c", q.redis)
    zones = [{"rows": [{"seats": [1]}]}]
    published = env("event.published", event_id=q.event, sale_opens_at="2026-01-01T01:00:00Z",
                    queue_opens_at=DATE, zones=zones)
    assert await processor.process(published, handlers["event.published"])
    assert (await q.redis.hgetall(q.key("meta")))["opens_before"] == str(3_600_000)
    # Sin el campo se conserva el margen configurado.
    await processor.process(env("event.published", event_id=q.event, sale_opens_at=DATE, zones=zones),
                            handlers["event.published"])
    assert (await q.redis.hgetall(q.key("meta")))["opens_before"] == str(15 * 60_000)


@pytest.mark.parametrize("kind,data", [
    ("event.published", {"event_id": "no-uuid", "zones": []}),
    ("event.published", {"zones": [{"rows": [{"seats": [1]}]}], "sale_opens_at": DATE,
                         "queue_opens_at": "2026-01-01T00:00:01Z"}),
    ("event.published", {"zones": [], "sale_opens_at": DATE}),
    ("event.status_changed", {"status": "X", "sale_opens_at": DATE}),
    ("event.status_changed", {"status": "PAUSED", "sale_opens_at": "2026-01-01T00:00:00"}),
    ("hold.created", {"user_id": 5, "pass_id": "x"}),
    ("hold.closed", {"user_id": str(uuid.uuid4()), "pass_id": "x", "reason": "PAID"}),
])
async def test_datos_invalidos_van_a_la_dlq_sin_registrarse(make, kind, data):
    q = make()
    message = env(kind, **{"event_id": q.event} | data)
    with pytest.raises(PermanentError):
        await RedisProcessor("c", q.redis).process(message, make_handlers(q.store)[kind])
    assert not await q.redis.keys("*")


async def test_hold_created_tardio_se_cuenta_y_no_revive_el_pase(make):
    """D4b: también si el usuario ya volvió a la fila (D5). Salir de la fila no es llegar tarde."""
    q = make(inactivity_limit_sec=0.01, inactivity_grace_sec=0)
    await q.selling()
    handlers = make_handlers(q.store)

    async def created(user, pass_id, message=None):
        envelope = Envelope(
            event_id=message or uuid.uuid4(), type="hold.created", producer="reservation-service",
            data={"hold_id": str(uuid.uuid4()), "event_id": q.event, "user_id": user,
                  "pass_id": pass_id, "created_at": DATE, "expires_at": DATE})
        await RedisProcessor("t", q.redis).process(envelope, handlers["hold.created"])

    def late():
        return metrics.LATE_HOLD_CREATED.labels(q.event)._value.get()

    slow, _, e1 = await q.join()
    back, _, e2 = await q.join()
    await asyncio.sleep(0.05)
    await q.tick()
    assert (await q.entry(slow))["status"] == "EXPIRED"
    message = uuid.uuid4()
    for _ in range(2):  # el duplicado no se cuenta
        await created(slow, e1.fields["pass_id"], message)
    assert late() == 1 and (await q.entry(slow))["status"] == "EXPIRED"
    assert await q.active() == 0

    await asyncio.sleep(0.1)
    await q.join(back)
    await created(back, e2.fields["pass_id"])
    assert late() == 2 and "first_hold_seen" not in await q.entry(back)

    left, _, e3 = await q.join()
    assert e3.status == "ADMITTED"
    await q.store.leave(q.event, left, e3.fields["entry_id"])
    await created(left, e3.fields["pass_id"])
    assert late() == 2
