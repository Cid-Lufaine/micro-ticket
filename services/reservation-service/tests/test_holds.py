"""POST/GET/DELETE /v1/holds por HTTP contra PostgreSQL real."""
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.rules import Seat, check_beneficiaries, check_seats
from conftest import new_pass, uid
from ticketguard_common.errors import ProblemError

S = [f"Z1-R1-S{n:02}" for n in range(1, 26)]


def problem(r):
    if r.status_code < 400:
        return r.status_code
    assert r.headers["content-type"] == "application/problem+json"
    return r.json()["code"]


# --- Respuesta y mensajes -----------------------------------------------------

async def test_retencion_creada(make):
    e = await make()
    [(user, pass_id, people)] = await e.buyers(1, friends=2)
    before = datetime.now(UTC)
    r = await e.hold(user, pass_id, [S[4], S[2], S[3]], people)
    body = r.json()
    assert r.status_code == 201 and "idempotent-replayed" not in r.headers
    assert (body["status"], body["event_id"], body["attempts_left"]) == ("ACTIVE", e.id, 3)
    assert body["total"] == {"amount_minor": 3000, "currency": "MXN"}
    assert {s["seat_id"]: s["beneficiary_id"] for s in body["seats"]} == dict(
        zip([S[4], S[2], S[3]], people, strict=True))
    left = datetime.fromisoformat(body["expires_at"]) - before
    assert timedelta(seconds=599) < left < timedelta(seconds=602)
    [created] = await e.outbox("hold.created")
    assert (created["hold_id"], created["user_id"], created["pass_id"]) == (
        body["id"], user, pass_id)  # D6
    assert created["expires_at"] == body["expires_at"]
    assert (await e.get(user, body["id"])).json() == body
    assert (await e.list(user, status="active")).json() == {"items": [body], "next_cursor": None}


async def test_lectura_y_cancelacion_solo_del_dueno(make):
    e = await make()
    [(user, pass_id, _), (other, _, _)] = await e.buyers(2)
    hold = (await e.hold(user, pass_id, S[:1])).json()["id"]
    for call in (e.get, e.cancel):
        assert problem(await call(other, hold)) == "not_found"
        assert problem(await call(user, uid())) == "not_found"
        assert problem(await call(user, hold, event=uid())) == "event_mismatch"
        assert problem(await call(user, "no-uuid")) == "validation_error"
    assert (await e.list(other)).json()["items"] == []
    r = await e.clients[0].get("/v1/holds", headers=e.headers(user), params={"event_id": uid()})
    assert problem(r) == "event_mismatch"


async def test_lista_paginada(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    ids = []
    for n in range(3):
        ids.insert(0, (await e.hold(user, pass_id, S[:1])).json()["id"])
        if n < 2:
            await e.cancel(user, ids[0])
    first = (await e.list(user, limit=2)).json()
    second = (await e.list(user, limit=2, cursor=first["next_cursor"])).json()
    assert [h["id"] for h in first["items"] + second["items"]] == ids
    assert second["next_cursor"] is None
    assert [h["id"] for h in (await e.list(user, status="active")).json()["items"]] == ids[:1]
    assert problem(await e.list(user, cursor="???")) == "validation_error"
    assert problem(await e.list(user, status="otro")) == "validation_error"


# --- Orden de las validaciones ------------------------------------------------

async def test_orden_exacto_de_las_validaciones(make):
    """Una petición con todos los defectos; se corrigen uno a uno en el orden del plan."""
    e = await make(selling=False)
    [(user, _, _), (rival, rival_pass, _)] = await e.buyers(2)
    stranger, used = uid(), uid()
    gone = await e.admit(user)
    await e.end(user, gone)
    bad_seats, good = [S[0], S[2]], S[:2]

    async def attempt(expected, *, key=None, header=uid(), pass_id=gone, seats=bad_seats,
                      people=(user, stranger)):
        r = await e.hold(user, pass_id, list(seats), list(people), key=key, header=header)
        assert problem(r) == expected
        return r

    # 1. Una clave ya usada con otro cuerpo prevalece sobre todo lo demás.
    other = await make()
    other_pass = await other.admit(user)
    assert (await other.hold(user, other_pass, S[:1], key=used)).status_code == 201
    await attempt("idempotency_key_reuse", key=used)
    # 2. Evento
    await attempt("event_mismatch")
    # 3. Pase
    h = {"header": e.id}
    await attempt("missing_header", **h, pass_id=None)
    await attempt("invalid_admission_pass", **h)
    await attempt("invalid_admission_pass", **h, pass_id="corto")
    r = await attempt("admission_not_ready", **h, pass_id=new_pass())
    assert (r.status_code, r.headers["retry-after"]) == (403, "1")
    await attempt("admission_expired", **h, pass_id=await e.admit(user, inactive_in=-1))
    h["pass_id"] = await e.admit(user)
    # 4. Venta
    await attempt("sale_not_open", **h)
    await e.status()
    await attempt("sale_not_open", **h)  # ON_SALE, pero aún sin event.published
    await e.publish()
    # 5. Contigüidad
    await attempt("seats_not_contiguous", **h)
    # 6. Beneficiarios
    h["seats"] = good
    assert (await attempt("invalid_beneficiary", **h)).json()["reason"] == "not_friend"
    await e.befriend(user, stranger, hours=23)
    assert (await attempt("invalid_beneficiary", **h)).json()["reason"] == "friendship_too_recent"
    await e.befriend(user, stranger, hours=24)
    # 7. Claims antes que asientos
    await e.befriend(rival, stranger)
    taken = (await e.hold(rival, rival_pass, good, [rival, stranger])).json()["id"]
    await attempt("beneficiary_already_has_ticket", **h)
    await e.cancel(rival, taken)
    assert (await e.hold(rival, rival_pass, S[1:2])).status_code == 201
    r = await attempt("seats_unavailable", **h)
    assert S[1] in r.json()["detail"]
    r = await e.hold(user, h["pass_id"], S[2:4], [user, stranger])
    assert r.status_code == 201


async def test_cuenta_sin_verificar_y_cabeceras_obligatorias(make):
    e = await make()
    user = uid()
    body = {"event_id": e.id, "seats": [{"seat_id": S[0], "beneficiary_id": user}]}
    post = e.clients[0].post
    assert problem(await post("/v1/holds", json=body)) == "unauthorized"
    assert problem(await post("/v1/holds", json=body, headers=e.headers(
        user, uid(), new_pass(), verified=False))) == "account_not_verified"
    for missing in ("X-Event-ID", "Idempotency-Key", "X-Admission-Pass"):
        headers = e.headers(user, uid(), new_pass())
        del headers[missing]
        assert problem(await post("/v1/holds", json=body, headers=headers)) == "missing_header"
    bad = {"event_id": e.id, "seats": [{"seat_id": "a\u0000", "beneficiary_id": user}]}
    assert problem(await post("/v1/holds", json=bad, headers=e.headers(
        user, uid(), new_pass()))) == "validation_error"


# --- Idempotencia -------------------------------------------------------------

async def test_repeticion_antes_que_el_pase_y_que_la_venta(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    key = uid()
    first = await e.hold(user, pass_id, S[:1], key=key)
    await e.end(user, pass_id)
    await e.status("PAUSED")
    for p in (pass_id, None, new_pass()):
        again = await e.hold(user, p, S[:1], key=key)
        assert (again.status_code, again.text) == (201, first.text)
        assert again.headers["idempotent-replayed"] == "true"
    r = await e.hold(user, pass_id, S[1:2], key=key)
    assert (r.status_code, problem(r)) == (422, "idempotency_key_reuse")
    # La clave es por usuario: la de otra persona no revela su respuesta.
    [(other, other_pass, _)] = await e.buyers(1)
    assert problem(await e.hold(other, other_pass, S[:1], key=key)) == "sale_not_open"


async def test_la_clave_vence_a_las_24_h_y_se_purga(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    key = uid()
    hold = (await e.hold(user, pass_id, S[:1], key=key)).json()["id"]
    await e.cancel(user, hold)
    await e.rows("UPDATE idempotency_keys SET created_at = now() - interval '25 h' WHERE key = :k",
                 k=key)
    r = await e.hold(user, pass_id, S[1:2], key=key)
    assert r.status_code == 201 and r.json()["id"] != hold
    await e.rows("UPDATE idempotency_keys SET created_at = now() - interval '25 h' WHERE key = :k",
                 k=key)
    await e.sweeper.purge()
    assert await e.rows("SELECT 1 FROM idempotency_keys WHERE key = :k", k=key) == []


async def test_otra_clave_devuelve_la_reserva_existente(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    first = (await e.hold(user, pass_id, S[:1])).json()
    key = uid()
    r = await e.hold(user, pass_id, S[5:6], key=key)
    assert (r.status_code, r.json()) == (200, first)
    # La repetición de ese 200 tampoco crea nada, aunque la reserva ya haya terminado.
    await e.cancel(user, first["id"])
    r = await e.hold(user, pass_id, S[5:6], key=key)
    assert (r.status_code, r.json()["id"]) == (200, first["id"])
    assert r.headers["idempotent-replayed"] == "true" and not await e.seats("HELD")


async def test_con_reserva_confirmada_responde_already_has_ticket(make, psp):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    hold = (await e.hold(user, pass_id, S[:1])).json()["id"]
    assert (await e.pay(user, hold)).status_code == 200
    assert problem(await e.hold(user, pass_id, S[1:2])) == "already_has_ticket"
    assert problem(await e.cancel(user, hold)) == "invalid_transition"


# --- Intentos (R10, D4) -------------------------------------------------------

async def test_tres_intentos_agotan_el_pase_y_uno_nuevo_empieza_en_cero(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    for n in range(1, 4):
        r = await e.hold(user, pass_id, S[:1])
        assert r.json()["attempts_left"] == 4 - n
        hold = r.json()["id"]
        if n == 2:
            await e.expire(hold)
            await e.sweeper.step()
            assert problem(await e.cancel(user, hold)) == "invalid_transition"
        else:
            assert (await e.cancel(user, hold)).status_code == 204
        assert (await e.get(user, hold)).json()["attempts_left"] == 3 - n
    closed = await e.outbox("hold.closed")
    assert [(m["reason"], m["attempts"], m["counts_as_attempt"]) for m in closed] == [
        ("CANCELLED_BY_USER", 1, True), ("EXPIRED", 2, True), ("CANCELLED_BY_USER", 3, True)]
    assert {m["pass_id"] for m in closed} == {pass_id}
    r = await e.hold(user, pass_id, S[:1])
    assert (r.status_code, problem(r), r.json()["attempts_left"]) == (403, "attempts_exhausted", 0)
    await e.end(user, pass_id, "ATTEMPTS_EXHAUSTED")  # IMP-6: sigue prevaleciendo
    assert problem(await e.hold(user, pass_id, S[:1])) == "attempts_exhausted"
    assert (await e.rows("SELECT count FROM attempts WHERE event_id = :e AND pass_id = :p",
                         p=pass_id)) == [(3,)]
    r = await e.hold(user, await e.admit(user), S[:1])
    assert (r.status_code, r.json()["attempts_left"]) == (201, 3)


async def test_la_inactividad_solo_afecta_a_la_primera_retencion(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    hold = (await e.hold(user, pass_id, S[:1])).json()["id"]
    await e.rows("UPDATE admissions SET inactive_expires_at = now() - interval '1 h' "
                 "WHERE pass_id = :p", p=pass_id)
    await e.cancel(user, hold)
    assert (await e.hold(user, pass_id, S[:1])).status_code == 201


async def test_evento_cancelado_libera_sin_contar_intento(make):
    e = await make()
    [(user, pass_id, _)] = await e.buyers(1)
    hold = (await e.hold(user, pass_id, S[:1])).json()["id"]
    await e.status("PAUSED")
    assert await e.sweeper.step() == 0  # en pausa la retención sigue
    await e.status("CANCELLED")
    await e.sweeper.step()
    assert (await e.get(user, hold)).json()["status"] == "CANCELLED"
    [closed] = await e.outbox("hold.closed")
    assert (closed["reason"], closed["counts_as_attempt"], closed["attempts"]) == (
        "EVENT_CANCELLED", False, 0)
    assert not await e.seats("HELD")


async def test_expiracion_por_configuracion(make):
    e = await make(hold_duration_sec=0.2)
    [(user, pass_id, people)] = await e.buyers(1, friends=5)
    hold = (await e.hold(user, pass_id, S[:6], people)).json()["id"]
    assert await e.sweeper.step() == 0 and len(await e.seats("HELD")) == 6

    await asyncio.sleep(0.25)
    assert await e.sweeper.step() >= 1
    assert not await e.seats("HELD")
    assert (await e.get(user, hold)).json()["status"] == "EXPIRED"
    await e.sweeper.measure()


# --- Reglas puras y contrato --------------------------------------------------

@pytest.mark.parametrize("seats,ok", [
    ([("a", "Z", "R", 1)], True),
    ([("a", "Z", "R", 3), ("b", "Z", "R", 1), ("c", "Z", "R", 2)], True),
    ([("a", "Z", "R", 1), ("b", "Z", "R", 3)], False),
    ([("a", "Z", "R", 1), ("b", "Z", "Q", 2)], False),
    ([("a", "Z", "R", 1), ("b", "Y", "R", 2)], False),
    ([(str(n), "Z", "R", n) for n in range(1, 7)], True),
    ([(str(n), "Z", "R", n) for n in range(1, 8)], False),
    ([], False)])
def test_contiguidad(seats, ok):
    found = [Seat(*s, 100) for s in seats]
    ids = [s.seat_id for s in found]
    if ok:
        return check_seats(ids, found, 6)
    with pytest.raises(ProblemError, match="seats_not_contiguous"):
        check_seats(ids, found, 6)


def test_asientos_repetidos_o_inexistentes():
    found = [Seat("a", "Z", "R", 1, 100)]
    for ids in (["a", "a"], ["a", "b"]):
        with pytest.raises(ProblemError, match="seats_not_contiguous"):
            check_seats(ids, found, 6)


def test_beneficiarios():
    opens = datetime(2026, 12, 5, tzinfo=UTC)
    limit = opens - timedelta(hours=24)
    check_beneficiaries("a", ["b", "a"], {"b": limit}, opens)
    check_beneficiaries("a", ["b"], {"b": limit}, opens)  # el comprador puede no ir
    for people, friends, reason in (
            (["a", "a"], {}, "duplicate_beneficiary"), (["b"], {}, "not_friend"),
            (["b"], {"b": limit + timedelta(microseconds=1)}, "friendship_too_recent")):
        with pytest.raises(ProblemError) as exc:
            check_beneficiaries("a", people, friends, opens)
        assert exc.value.extra["reason"] == reason


async def test_todo_codigo_usado_esta_documentado_en_post_holds(make):
    spec = Path("/contracts/openapi/ticketguard-v1.yaml").read_text(encoding="utf-8")
    for code in ("admission_expired", "attempts_exhausted", "duplicate_beneficiary"):
        assert code in spec
