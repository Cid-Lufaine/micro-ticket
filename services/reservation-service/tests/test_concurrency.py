"""Concurrencia contra PostgreSQL real, con dos instancias (E1; M5, M6).

Se comprueba la invariante, no el reparto de códigos: con la máquina cargada una petición puede recibir
503 (lock_timeout o pool agotado), que no deja rastro y se puede repetir.
"""
import asyncio
import random
from collections import Counter

from conftest import new_pass, uid
from sqlalchemy import text

ROW = [f"Z1-R1-S{n:02}" for n in range(1, 26)]
BUSY = "service_unavailable"


def codes(responses):
    return Counter(r.status_code if r.status_code < 400 else r.json()["code"] for r in responses)


def only(responses, *allowed):
    """Solo los códigos esperados o 503; devuelve el recuento."""
    got = codes(responses)
    assert set(got) <= {*allowed, BUSY}, got
    return got


async def check_winners(e, responses, limit=None):
    """Sin solapamiento: lo retenido es exactamente lo de los 201. Devuelve cuántos hubo."""
    won = [r.json() for r in responses if r.status_code == 201]
    taken = [s["seat_id"] for h in won for s in h["seats"]]
    assert len(taken) == len(set(taken)) and set(taken) == await e.seats("HELD")
    assert len(await e.rows("SELECT 1 FROM claims WHERE event_id = :e")) == len(taken)
    assert len(await e.outbox("hold.created")) == len(won)
    assert await e.rows("SELECT 1 FROM attempts WHERE event_id = :e") == []  # R9
    assert limit is None or len(won) <= limit
    return len(won)


async def test_200_peticiones_por_el_mismo_bloque_de_6(make):
    e = await make()
    buyers = await e.buyers(200, friends=5)
    got = await asyncio.gather(*(e.hold(u, p, ROW[:6], people) for u, p, people in buyers))
    only(got, 201, "seats_unavailable")
    if not await check_winners(e, got, limit=1):  # todos 503: el bloque sigue libre
        u, p, people = buyers[0]
        assert (await e.hold(u, p, ROW[:6], people)).status_code == 201
    # Ni un 409 ni un 503 dejan clave o reserva: el perdedor puede elegir otros asientos.
    for status in (409, 503):
        for (u, p, people), r in zip(buyers[1:], got[1:], strict=True):
            if r.status_code == status:
                first = 6 if status == 409 else 12
                assert (await e.hold(u, p, ROW[first:first + 6], people)).status_code == 201
                break


async def test_200_peticiones_aleatorias_sobre_10_asientos_no_se_solapan(make):
    e = await make(selling=False)
    await e.publish(rows=1, seats=10)
    await e.status()
    rng = random.Random(7)
    buyers = await e.buyers(200, friends=5)

    async def attempt(user, pass_id, people):
        n = rng.randint(1, 6)
        start = rng.randint(0, 10 - n)
        seats = ROW[start:start + n]
        rng.shuffle(seats)
        return await e.hold(user, pass_id, seats, people[:n])

    got = await asyncio.gather(*(attempt(*b) for b in buyers))
    only(got, 201, "seats_unavailable")
    await check_winners(e, got)


async def test_bloques_solapados_en_orden_inverso_no_se_interbloquean(make):
    e = await make()
    buyers = await e.buyers(100, friends=5)
    got = await asyncio.gather(*(
        e.hold(u, p, (ROW[i % 5:i % 5 + 6])[::1 if i % 2 else -1], people)
        for i, (u, p, people) in enumerate(buyers)))
    only(got, 201, "seats_unavailable")
    await check_winners(e, got, limit=1)


async def test_50_reintentos_simultaneos_con_la_misma_clave(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    key = uid()
    got = await asyncio.gather(*(e.hold(user, pass_id, ROW[:1], key=key) for _ in range(50)))
    only(got, 201)
    again = await e.hold(user, pass_id, ROW[:1], key=key)  # la clave sigue siendo utilizable
    assert again.status_code == 201
    got = [r for r in got if r.status_code == 201] + [again]
    assert len({r.text for r in got}) == 1
    assert sum("idempotent-replayed" not in r.headers for r in got) == 1
    assert len(await e.outbox("hold.created")) == 1


async def test_50_peticiones_con_claves_distintas_crean_una_reserva(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    got = await asyncio.gather(*(e.hold(user, pass_id, [s]) for s in ROW * 2))
    assert only(got, 200, 201)[201] <= 1
    ids = {r.json()["id"] for r in got if r.status_code < 300}
    assert len(ids) <= 1 and len(await e.seats("HELD")) == len(ids)


async def test_dos_pases_del_mismo_usuario_crean_una_reserva(make):
    e = await make()
    user = uid()
    passes = [await e.admit(user) for _ in range(20)]
    got = await asyncio.gather(*(e.hold(user, p, [s]) for p, s in zip(passes, ROW, strict=False)))
    assert only(got, 200, 201)[201] <= 1
    assert len({r.json()["id"] for r in got if r.status_code < 300}) <= 1
    assert len(await e.seats("HELD")) <= 1


async def test_una_persona_no_queda_en_dos_retenciones(make):
    """I2: grupos de amigos que se incluyen unos a otros en distinto orden."""
    e = await make()
    people = [uid() for _ in range(6)]
    for i, a in enumerate(people):
        for b in people[i + 1:]:
            await e.befriend(a, b)
    passes = [await e.admit(p) for p in people]
    rows = [[f"Z1-R{r}-S{n:02}" for n in range(s, s + 6)] for r in (1, 2, 3) for s in (1, 7)]
    got = await asyncio.gather(*(
        e.hold(u, p, seats, random.sample(people, 6))
        for u, p, seats in zip(people, passes, rows, strict=True)))
    only(got, 201, "beneficiary_already_has_ticket")
    await check_winners(e, got, limit=1)


async def test_dos_compradores_con_el_mismo_beneficiario(make):
    """I2: el único solape es un amigo común; asientos y compradores son distintos."""
    for _ in range(15):
        e = await make()
        a, b, shared = uid(), uid(), uid()
        for buyer in (a, b):
            await e.befriend(buyer, shared)
        passes = [await e.admit(a), await e.admit(b)]
        seats = [ROW[:2], ROW[10:12]]
        got = await asyncio.gather(*(
            e.hold(u, p, s, [u, shared])
            for u, p, s in zip((a, b), passes, seats, strict=True)))
        only(got, 201, "beneficiary_already_has_ticket")
        if not await check_winners(e, got, limit=1):
            continue
        won = 0 if got[0].status_code == 201 else 1
        lost = 1 - won
        assert await e.seats("HELD") == set(seats[won])
        claims = await e.rows("SELECT user_id::text FROM claims WHERE event_id = :e")
        assert {u for u, in claims} == {(a, b)[won], shared} and len(claims) == 2
        # El perdedor no deja rastro: sin el amigo común, el perdedor sí retiene los mismos asientos.
        assert (await e.hold((a, b)[lost], passes[lost], seats[lost][:1])).status_code == 201


async def test_cancelar_y_expirar_a_la_vez_cuenta_un_solo_cierre(make):
    e = await make(max_failed_attempts=3)
    buyers = await e.buyers(20)
    holds = [(await e.hold(u, p, [s])).json()["id"]
             for (u, p, _), s in zip(buyers, ROW, strict=False)]
    for h in holds:
        await e.expire(h)
    results = await asyncio.gather(
        *(e.cancel(u, h) for (u, _, _), h in zip(buyers, holds, strict=True)),
        *(e.cancel(u, h) for (u, _, _), h in zip(buyers, holds, strict=True)),
        *(e.sweeper.step() for _ in range(6)))
    assert {r.status_code for r in results[:40]} <= {204, 409, 503}
    await e.sweeper.step()
    closed = await e.outbox("hold.closed")
    assert sorted(m["hold_id"] for m in closed) == sorted(holds)  # I5
    assert {m["attempts"] for m in closed} == {1} and not await e.seats("HELD")


async def test_dos_barridos_a_la_vez_liberan_todo_una_vez(make):
    e = await make()
    await e.publish(rows=10, seats=25)
    seats = sorted(await e.seats("FREE"))
    buyers = await e.buyers(120)
    got = await asyncio.gather(*(
        e.hold(u, p, [s]) for (u, p, _), s in zip(buyers, seats, strict=False)))
    held = only(got, 201)[201]
    assert held == len(await e.seats("HELD"))
    await e.rows("UPDATE reservations SET expires_at = clock_timestamp() WHERE event_id = :e")
    done = 1
    while done:
        done = sum(await asyncio.gather(*(e.sweeper.step() for _ in range(4))))
    assert not await e.seats("HELD") and len(await e.outbox("hold.closed")) == held


async def test_el_tercer_cierre_y_una_retencion_nueva_no_se_cruzan(make):
    """Una petición que leyó attempts = 2 no puede retener después del tercer cierre."""
    e = await make()
    for _ in range(8):
        user = uid()
        pass_id = await e.admit(user)
        for _ in range(2):
            h = (await e.hold(user, pass_id, ROW[:1])).json()["id"]
            await e.cancel(user, h)
        h = (await e.hold(user, pass_id, ROW[:1])).json()["id"]
        results = await asyncio.gather(
            *(e.hold(user, pass_id, [s]) for s in ROW[1:6]), e.cancel(user, h),
            *(e.hold(user, pass_id, [s]) for s in ROW[6:12]))
        if results[5].status_code == 503:
            assert (await e.cancel(user, h)).status_code == 204
        else:
            assert results[5].status_code == 204
        only(results[:5] + results[6:], 200, "attempts_exhausted")
        assert not await e.seats("HELD")


async def test_contencion_con_admission_ended(make):
    """admission.ended a la vez que la retención: o gana la retención completa o un 403 limpio."""
    e = await make()
    buyers = await e.buyers(20)
    got = await asyncio.gather(
        *(e.hold(u, p, [s]) for (u, p, _), s in zip(buyers, ROW, strict=False)),
        *(e.end(u, p) for u, p, _ in buyers))
    only(got[:20], 201, "invalid_admission_pass")
    assert len(await e.seats("HELD")) == codes(got[:20])[201]


async def test_un_fallo_interno_deshace_todo_y_no_cuenta_intento(make):
    """R9: lock_timeout (500 ms) sobre un asiento bloqueado por otra transacción."""
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    key = uid()
    async with e.sessions.begin() as session:
        await session.execute(text("SELECT 1 FROM seats WHERE event_id = :e AND seat_id = :s "
                                   "FOR UPDATE"), {"e": e.id, "s": ROW[0]})
        r = await e.hold(user, pass_id, ROW[:1], key=key)
    assert (r.status_code, r.json()["code"], r.headers["retry-after"]) == (
        503, "service_unavailable", "1")
    for table in ("reservations", "claims", "attempts"):
        assert await e.rows(f"SELECT 1 FROM {table} WHERE event_id = :e") == []
    assert not await e.seats("HELD")
    r = await e.hold(user, pass_id, ROW[:1], key=key)
    assert r.status_code == 201 and "idempotent-replayed" not in r.headers


async def test_pase_de_otra_persona_no_bloquea_ni_sirve(make):
    e = await make()
    [(_, pass_id, _)] = await e.buyers(1)
    thief = uid()
    await e.admit(thief)
    r = await e.hold(thief, pass_id, ROW[:1])
    assert r.json()["code"] == "invalid_admission_pass"
    assert (await e.hold(thief, new_pass(), ROW[:1])).json()["code"] == "admission_not_ready"
