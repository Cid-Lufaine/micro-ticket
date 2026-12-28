import math
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jsonschema
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

import catalog  # noqa: E402
import seeder  # noqa: E402
import seed  # noqa: E402
import stubkit  # noqa: E402
import token_stub  # noqa: E402
from ticketguard_common.auth import current_user  # noqa: E402
from ticketguard_common.errors import ProblemError  # noqa: E402

NOW = datetime(2026, 12, 5, 20, tzinfo=UTC)


@pytest.mark.parametrize("kind,seats", [("C", 1000), ("B", 5000)])
def test_capacidad_asientos_unicos_y_numeracion_contigua(kind, seats):
    event = catalog.published("x", kind, NOW)
    ids = [s["seat_id"] for z in event["zones"] for r in z["rows"] for s in r["seats"]]
    assert catalog.capacity(event) == seats == len(set(ids))
    for z in event["zones"]:
        assert z["price"]["amount_minor"] > 0
        for r in z["rows"]:
            assert [s["number"] for s in r["seats"]] == list(range(1, len(r["seats"]) + 1))


def _bbox(zones):
    pts = [(s["x"], s["y"]) for z in zones for r in z["rows"] for s in r["seats"]]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return pts, max(xs) - min(xs), max(ys) - min(ys)


@pytest.mark.parametrize("shape", list(catalog.VENUES))
def test_salas_con_forma_validas_y_sin_asientos_encimados(shape):
    zones, plan = catalog.venue(shape)
    event = catalog.published("x", "", NOW, shape)
    ids = [s["seat_id"] for z in zones for r in z["rows"] for s in r["seats"]]
    assert len(ids) == len(set(ids)) == catalog.capacity(event)
    assert event["venue_class"] == catalog.VENUES[shape][1] and plan["shape"] == shape
    for z in event["zones"]:  # el mensaje no lleva coordenadas
        assert "-R" not in z["zone_id"]
        for r in z["rows"]:
            assert [s["number"] for s in r["seats"]] == list(range(1, len(r["seats"]) + 1))
            assert all(set(s) == {"seat_id", "number"} for s in r["seats"])
    stubkit.message("event.published", catalog.PRODUCER, event)
    pts, _, _ = _bbox(zones)
    cells = {}
    for p in pts:
        cells.setdefault((int(p[0] // 1), int(p[1] // 1)), []).append(p)
    for (cx, cy), here in cells.items():
        near = [q for dx in (-1, 0, 1) for dy in (-1, 0, 1) for q in cells.get((cx + dx, cy + dy), [])]
        assert all(p is q or math.dist(p, q) >= 0.98 for p in here for q in near)


def test_salas_de_menor_a_mayor_con_su_forma():
    sizes = [catalog.capacity({"zones": catalog.venue(s)[0]}) for s in ("teatro", "auditorio", "estadio")]
    assert sizes[0] < sizes[1] < sizes[2]
    _, w, h = _bbox(catalog.venue("teatro")[0])
    assert 0.8 < w / h < 1.25  # cuadrada
    zones, _ = catalog.venue("auditorio")
    first, last = zones[0]["rows"], zones[-3]["rows"]  # cono: las filas crecen al alejarse
    assert len(last[-1]["seats"]) > len(first[0]["seats"])
    zones, plan = catalog.venue("estadio")
    cx, cy, rx, ry = plan["field"]
    pts, _, _ = _bbox(zones)
    assert all(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 > 1 for x, y in pts)  # gradas fuera del campo
    assert not [p for p in pts if p[0] < cx - rx and abs(p[1] - cy) < 8]  # nada detrás del escenario


def test_seed_estable_y_amistades_validas():
    envelopes, manifest, tokens = seed.build(13, 1200, NOW)
    again = seed.build(13, 1200, NOW)[0]
    assert [e.data for e in envelopes] == [e.data for e in again]
    assert not {e.event_id for e in envelopes} & {e.event_id for e in again}
    assert [e["capacity"] for e in manifest["events"]] == [1000, 5000]
    links = [e.data for e in envelopes if e.type == "friendship.created"]
    assert len(links) == 15 * 2 + 1 == manifest["friendships"]
    limit = NOW + timedelta(seconds=1200) - timedelta(hours=24)
    recent = [x for x in links if datetime.fromisoformat(x["since"]) > limit]
    assert len(recent) == 1
    assert all(x["user_id"] != x["friend_id"] for x in links)
    assert len({t[1] for t in tokens}) == 13 + 2


def test_evento_con_apertura_de_fila_propia_cumple_el_contrato():
    messages, shown = seeder.event("x", "Puebla", "Auditorio", "teatro", NOW + timedelta(hours=1), catalog.OWNER_ID,
                                   NOW)
    assert messages[0].data["queue_opens_at"] == shown["queue_opens_at"] == "2026-12-05T20:00:00Z"
    assert "queue_opens_at" not in seeder.event("x", "P", "A", "teatro", NOW, catalog.OWNER_ID)[0][0].data


def test_un_mensaje_fuera_de_contrato_no_se_construye():
    with pytest.raises(jsonschema.ValidationError):
        stubkit.message("event.status_changed", "catalog-service", {"event_id": "x"})


def test_tokens_los_acepta_la_libreria():
    uid = token_stub.user_id("user-0001")
    user = current_user(f"Bearer {token_stub.make_token(uid)}")
    assert (user.user_id, user.role, user.verified) == (uid, "user", True)
    assert not current_user(f"Bearer {token_stub.make_token(uid, verified=False)}").verified
    assert current_user(f"Bearer {token_stub.make_token(uid, role='manager')}").role == "manager"
    with pytest.raises(ProblemError):
        current_user(f"Bearer {token_stub.make_token(uid, ttl_sec=-60)}")


def test_seeder_eventos_validos_y_correos_legibles():
    owner = stubkit.stable_id("gerente")
    envelopes, shown = seeder.event("Noche de Rock", "Monterrey", "Arena", "teatro", NOW, owner)
    assert [e.type for e in envelopes] == ["event.published", "event.status_changed"]
    assert envelopes[0].data["owner_id"] == owner and envelopes[1].data["status"] == "ON_SALE"
    assert shown["city"] == "Monterrey" and shown["capacity"] == 900
    assert shown["event_id"] == envelopes[0].data["event_id"]
    assert seeder.email("Fabián") == "fabian@ticketguard.test"
    assert len({seeder.email(n) for g in seeder.GROUPS for n in g}) == 12
    assert [opens for *_, opens in seeder.EVENTS] == [-60, 180, 7200]


def test_demo_con_una_parte_de_la_sala_ocupada_fuera_de_venta():
    messages, shown = seeder.event("x", "P", "A", "estadio", NOW, catalog.OWNER_ID, occupied_share=0.2)
    every = {s["seat_id"] for z in shown["zones"] for r in z["rows"] for s in r["seats"]}
    on_sale = {s["seat_id"] for z in messages[0].data["zones"] for r in z["rows"] for s in r["seats"]}
    off = set(shown["off_sale"])
    assert 0.17 < len(off) / len(every) < 0.23
    assert not off & on_sale and off | on_sale == every
    assert shown["capacity"] == len(on_sale)
    again = seeder.event("x", "P", "A", "estadio", NOW, catalog.OWNER_ID, occupied_share=0.2)[1]
    assert again["off_sale"] == shown["off_sale"]  # reproducible
    assert seeder.event("x", "P", "A", "teatro", NOW, catalog.OWNER_ID)[1]["off_sale"] == []
    assert seeder.OCCUPIED_SHARE == 0.2
