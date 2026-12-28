"""Scripts de la fila contra Redis real."""
import asyncio
import json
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


# --- Entrada -----------------------------------------------------------------

async def test_evento_desconocido_y_fila_sin_abrir(make):
    q = make(queue_opens_before_sale_min=15)
    assert (await q.join())[1] == "NOT_FOUND"
    await q.publish(opens_in=16 * 60)
    assert (await q.join())[1] == "NOT_OPEN"
    await q.publish(opens_in=14 * 60)
    assert (await q.join())[1] == "CREATED"


async def test_fila_abierta_una_hora_antes_con_queue_opens_at(make):
    q = make(queue_opens_before_sale_min=15)
    await q.publish(opens_in=3600, opens_before_ms=3_600_000)
    _, code, entry = await q.join()
    assert code == "CREATED" and entry.status == "WAITING"
    await q.publish(opens_in=3600, opens_before_ms=59 * 60_000)
    assert (await q.join())[1] == "NOT_OPEN"


async def test_misma_entrada_y_posicion_al_refrescar(make):
    q = make()
    await q.publish()
    joined = [await q.join() for _ in range(5)]
    for i, (user, _, entry) in enumerate(joined, 1):
        _, code, again = await q.join(user)
        assert code == "EXISTING" and again == entry and again.position == i
        assert await q.store.get(q.event, user, entry.fields["entry_id"]) == entry


async def test_altas_simultaneas_del_mismo_usuario_crean_una_entrada(make):
    q = make()
    await q.publish()
    user = str(uuid.uuid4())
    results = await asyncio.gather(*(q.join(user) for _ in range(100)))
    assert sorted(r[1] for r in results) == ["CREATED"] + ["EXISTING"] * 99
    assert len({r[2].fields["entry_id"] for r in results}) == 1
    assert await q.redis.zcard(q.key("waiting")) == 1


async def test_carrera_por_el_ultimo_lugar_de_la_fila(make):
    q = make()
    await q.publish(capacity=10)
    codes = [r[1] for r in await asyncio.gather(*(q.join() for _ in range(80)))]
    assert codes.count("CREATED") == 30 and codes.count("FULL") == 50


async def test_el_limite_cuenta_admitidos_y_se_libera(make):
    q = make()
    await q.publish(capacity=1)
    users = [(await q.join())[0] for _ in range(3)]
    await q.status("ON_SALE")
    await q.tick()
    assert await q.active() == 3
    assert (await q.join())[1] == "FULL"
    # Quien ya está dentro sigue recibiendo su entrada con la fila llena.
    assert (await q.join(users[1]))[1] == "EXISTING"
    await q.store.leave(q.event, users[0], (await q.entry(users[0]))["entry_id"])
    assert (await q.join())[1] == "CREATED"


async def test_paso_directo_solo_sin_espera_y_con_presupuesto(make):
    q = make(admission_cap_active_passes=2)
    await q.publish()
    assert (await q.join())[2].status == "WAITING"  # aún no hay ON_SALE
    await q.status("ON_SALE")
    assert (await q.join())[2].status == "WAITING"  # hay alguien delante
    await q.tick()
    assert await q.active() == 2
    assert (await q.join())[2].status == "WAITING"  # tope alcanzado

    q = make()
    await q.selling()
    user, code, entry = await q.join()
    assert code == "CREATED" and entry.status == "ADMITTED" and entry.position is None
    granted = [m for m in await q.outbox() if m["data"]["user_id"] == user]
    assert [m["data"]["pass_id"] for m in granted] == [entry.fields["pass_id"]]
    validate(granted[0])


# --- Admisión ----------------------------------------------------------------

async def test_tasa_en_ventana_deslizante_y_orden_de_llegada(make):
    q = make(admission_rate_per_sec=20)
    await q.publish()
    users = [(await q.join())[0] for _ in range(60)]
    await q.status("ON_SALE")
    async with asyncio.timeout(10):
        while await q.active() < 60:  # mucho más rápido que el worker real
            await asyncio.gather(q.tick(), q.tick())
    entries = [await q.entry(u) for u in users]
    times = [int(e["admitted_at"]) for e in entries]
    assert times == sorted(times)
    for start in times:
        assert sum(start <= t < start + 1000 for t in times) <= 20
    assert 1900 <= times[-1] - times[0] < 4000
    assert len({e["pass_id"] for e in entries}) == 60


async def test_paso_directo_comparte_la_tasa(make):
    q = make(admission_rate_per_sec=10)
    await q.selling()
    users = [(await q.join())[0] for _ in range(50)]
    statuses = [(await q.entry(u))["status"] for u in users]
    assert statuses == ["ADMITTED"] * 2 + ["WAITING"] * 48  # ráfaga: 0,2 s de tasa


async def test_el_tope_nunca_se_supera_y_el_hueco_se_reutiliza(make):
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


async def test_admision_espera_a_on_sale_y_a_la_hora_y_se_pausa(make):
    q = make()
    await q.publish()
    await q.join()
    assert (await q.tick())[1:3] == ["OPEN", 0]
    await q.status("ON_SALE", opens_in=0.3)
    assert (await q.tick())[1:3] == ["OPEN", 0]
    await asyncio.sleep(0.35)
    await q.status("PAUSED")
    assert (await q.tick())[1:3] == ["PAUSED", 0]
    assert (await q.join())[1] == "CREATED"  # en pausa se puede hacer fila
    await q.status("ON_SALE")
    assert (await q.tick())[1:3] == ["ADMITTING", 2]


async def test_mensajes_emitidos_con_id_unico_y_fecha_correcta(make):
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


# --- Fin del pase ------------------------------------------------------------

async def test_salir(make):
    q = make()
    await q.publish()
    a, _, ea = await q.join()
    b, _, eb = await q.join()
    assert not await q.store.leave(q.event, b, ea.fields["entry_id"])  # ajena
    assert await q.store.leave(q.event, a, ea.fields["entry_id"])
    assert (await q.entry(a))["status"] == "LEFT" and not await q.outbox()
    await q.status("ON_SALE")
    await q.tick()
    for _ in range(2):  # repetible
        assert await q.store.leave(q.event, b, eb.fields["entry_id"])
    e = await q.entry(b)
    assert e["status"] == "DONE" and await q.active() == 0
    ended = await q.outbox("admission.ended")
    assert [(m["data"]["pass_id"], m["data"]["reason"]) for m in ended] == [(e["pass_id"], "LEFT")]
    validate(ended[0])


async def test_reingreso_al_final_con_entrada_nueva(make):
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


async def test_inactividad_con_margen_y_la_retencion_la_detiene(make):
    q = make(inactivity_limit_sec=0.2, inactivity_grace_sec=0.6)
    await q.selling()
    idle, _, _ = await q.join()
    busy, _, e2 = await q.join()
    closed, _, e3 = await q.join()
    await q.hold(busy, e2.fields["pass_id"])
    # hold.closed adelantado a hold.created: también prueba que hubo retención.
    await q.hold(closed, e3.fields["pass_id"], "closed", "EXPIRED", 1)
    await asyncio.sleep(0.3)  # pasado el límite, dentro del margen
    assert (await q.tick())[3] == 0
    await asyncio.sleep(0.6)
    assert (await q.tick(expire=False))[3] == 0  # arranque: aún no se vence a nadie
    assert (await q.tick())[3] == 1
    assert [(await q.entry(u))["status"] for u in (idle, busy, closed)] == [
        "EXPIRED", "ADMITTED", "ADMITTED"]
    ended = await q.outbox("admission.ended")
    assert [(m["data"]["user_id"], m["data"]["reason"]) for m in ended] == [(idle, "INACTIVE")]


async def test_hold_closed_termina_el_pase_solo_con_paid_o_tres_intentos(make):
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


async def test_d6_un_pase_no_vigente_no_tiene_ningun_efecto(make):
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
            assert await q.redis.exists(f"processed:{message}")  # registrado
            assert await q.hold(user, old, kind, reason, n, message) == "DUPLICATE"
        assert await snapshot() == before

    await ignored()  # DONE: el pase coincide, pero ya no es vigente
    await q.status("PAUSED")
    await q.join(user)
    await ignored()  # WAITING
    await q.status("ON_SALE")
    await q.tick()
    assert (await q.entry(user))["status"] == "ADMITTED"
    await ignored()  # ADMITTED con otro pase
    assert await q.hold(str(uuid.uuid4()), old) == "IGNORED"  # usuario sin entrada


# --- Ciclo de vida del evento ------------------------------------------------

async def test_mensajes_duplicados_y_fuera_de_orden(make):
    q = make()
    assert await q.status("ON_SALE", at=1000) == "OK"  # antes que published
    assert (await q.join())[1] == "NOT_FOUND"
    assert await q.publish(capacity=5, at=900, message="m") == "OK"
    assert await q.publish(capacity=9, at=900, message="m") == "DUPLICATE"
    assert (await q.join())[2].status == "ADMITTED"
    assert await q.publish(capacity=9, at=800) == "STALE"
    assert await q.status("PAUSED", at=999) == "STALE"
    meta = await q.redis.hgetall(q.key("meta"))
    assert (meta["capacity"], meta["max_entries"], meta["sale_status"]) == ("5", "15", "ON_SALE")


async def test_un_tick_antes_de_conocer_la_capacidad_no_falla(make):
    q = make()
    await q.status("ON_SALE")
    assert (await q.tick())[1:3] == ["UNKNOWN", 0]


async def test_cancelacion_cierra_la_fila_y_termina_los_pases_por_lotes(make):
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


async def test_cierre_de_venta_no_termina_los_pases(make):
    q = make(admission_cap_active_passes=1)
    await q.publish()
    a, b = [(await q.join())[0] for _ in range(2)]
    await q.status("ON_SALE")
    await q.tick()
    await q.status("CLOSED")
    assert (await q.tick())[1] == "CLOSED"
    assert (await q.entry(a))["status"] == "ADMITTED"
    assert (await q.entry(b))["ended_reason"] == "EVENT_CLOSED"
