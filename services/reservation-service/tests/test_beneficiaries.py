"""GET /v1/beneficiaries/{eventId} (IMP-49): a quién puede comprarle asientos un usuario."""
from conftest import uid

S = [f"Z1-R1-S{n:02}" for n in range(1, 26)]


async def people(e, user, event=None, header=None):
    return await e.clients[0].get(f"/v1/beneficiaries/{event or e.id}", headers=e.headers(user, event=header))


def state(body):
    return {p["user_id"]: p.get("reason", "ok") for p in body["people"]}


async def test_marca_quien_tiene_asiento_y_amistades_recientes(make):
    e = await make()
    [(me, _, [_, seated, free])] = await e.buyers(1, friends=2)
    recent = uid()
    await e.befriend(recent, me, hours=1)  # R4: menos de 24 h antes de la venta
    r = await people(e, me)
    body = r.json()
    assert r.status_code == 200 and body["can_buy"] is True and body["event_id"] == e.id
    assert body["people"][0] == {"user_id": me, "is_self": True, "available": True}
    assert state(body) == {me: "ok", seated: "ok", free: "ok", recent: "friendship_too_recent"}
    # El amigo retiene su propio asiento: ya no se le puede comprar uno (I2).
    pass_id = await e.admit(seated)
    assert (await e.hold(seated, pass_id, S[:1])).status_code == 201
    body = (await people(e, me)).json()
    assert state(body)[seated] == "has_seat" and body["can_buy"] is True


async def test_tras_su_compra_ya_no_puede_comprar(make, psp):
    e = await make()
    buyer, _, _, hold = await e.held(S[:1])
    assert (await e.pay(buyer, hold)).status_code == 200
    body = (await people(e, buyer)).json()
    assert body["can_buy"] is False and state(body)[buyer] == "has_seat"


async def test_recibido_de_un_amigo(make, psp):
    e = await make()
    [(ana, pass_id, [_, bruno])] = await e.buyers(1, friends=1)
    r = await e.hold(ana, pass_id, S[:2], [ana, bruno])
    assert (await e.pay(ana, r.json()["id"])).status_code == 200
    body = (await people(e, bruno)).json()
    assert body["can_buy"] is True  # Bruno no compró: puede hacer su propia compra para otros amigos
    assert state(body) == {bruno: "has_seat", ana: "has_seat"}


async def test_evento_desconocido_o_cabecera_distinta(make):
    e = await make()
    other = uid()
    r = await people(e, uid(), event=other, header=other)
    assert (r.status_code, r.json()["code"]) == (404, "not_found")
    r = await people(e, uid(), header=other)
    assert (r.status_code, r.json()["code"]) == (422, "event_mismatch")
