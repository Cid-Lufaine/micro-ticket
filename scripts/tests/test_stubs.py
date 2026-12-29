import math
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jsonschema
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

import catalog  # noqa: E402
import occupancy  # noqa: E402
import seeder  # noqa: E402
import seed  # noqa: E402
import stubkit  # noqa: E402
import token_stub  # noqa: E402
from ticketguard_common import testing  # noqa: E402
from ticketguard_common.auth import current_user  # noqa: E402
from ticketguard_common.errors import ProblemError  # noqa: E402

NOW = datetime(2026, 12, 5, 20, tzinfo=UTC)


@pytest.mark.parametrize("kind,seats", [("C", 1000), ("B", 5000)])
def test_capacity_unique_seats_and_contiguous_numbers(kind, seats):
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
def test_shaped_venues_are_valid_and_seats_do_not_overlap(shape):
    zones, plan = catalog.venue(shape)
    event = catalog.published("x", "", NOW, shape)
    ids = [s["seat_id"] for z in zones for r in z["rows"] for s in r["seats"]]
    assert len(ids) == len(set(ids)) == catalog.capacity(event)
    assert event["venue_class"] == catalog.VENUES[shape][1] and plan["shape"] == shape
    for z in event["zones"]:  # the message carries no coordinates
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


def test_venues_from_smallest_to_largest_with_their_shape():
    sizes = [catalog.capacity({"zones": catalog.venue(s)[0]}) for s in ("theater", "auditorium", "stadium", "grand_stadium")]
    assert sizes[0] < sizes[1] < sizes[2] < sizes[3] == 20_000
    _, w, h = _bbox(catalog.venue("theater")[0])
    assert 0.8 < w / h < 1.25  # square
    zones, _ = catalog.venue("auditorium")
    first, last = zones[0]["rows"], zones[-3]["rows"]  # cone: the rows grow away from the stage
    assert len(last[-1]["seats"]) > len(first[0]["seats"])
    for shape in ("stadium", "grand_stadium"):
        zones, plan = catalog.venue(shape)
        cx, cy, rx, ry = plan["field"]
        pts, _, _ = _bbox(zones)
        assert all(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 > 1 for x, y in pts)  # stands outside the field
        assert not [p for p in pts if p[0] < cx - rx and abs(p[1] - cy) < 8]  # nothing behind the stage


def test_stable_seed_and_valid_friendships():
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


def test_a_message_outside_the_contract_is_not_built():
    with pytest.raises(jsonschema.ValidationError):
        stubkit.message("event.status_changed", "catalog-service", {"event_id": "x"})


async def test_the_library_accepts_the_stub_tokens(monkeypatch):
    monkeypatch.setattr(token_stub, "signing_key", lambda: (testing.KID, testing._key))
    uid = token_stub.user_id("user-0001")
    user = await current_user(f"Bearer {token_stub.make_token(uid)}")
    assert (user.user_id, user.role, user.verified) == (uid, "user", True)
    assert not (await current_user(f"Bearer {token_stub.make_token(uid, verified=False)}")).verified
    assert (await current_user(f"Bearer {token_stub.make_token(uid, role='manager')}")).role == "manager"
    with pytest.raises(ProblemError):
        await current_user(f"Bearer {token_stub.make_token(uid, ttl_sec=-60)}")


def test_seeder_demo_events_and_readable_emails():
    # The events themselves are created through catalog-service (its tests check event.published).
    assert len(seeder.CATALOG_EVENTS) + len(seeder.CONCERTS) == 18  # SAD 1.5
    assert [opens for *_, opens in seeder.CATALOG_EVENTS] == [-60, 180, 7200, -60, 3600, 86400]
    assert {shape for _, _, _, shape, _ in seeder.CATALOG_EVENTS} == {"theater", "auditorium", "stadium", "grand_stadium"}
    assert {genre for _, genre, *_ in seeder.CATALOG_EVENTS} <= {"rock", "pop", "electronic", "indie", "jazz",
                                                                 "acoustic", "classical", "latin", "other"}
    assert seeder.TEST_SHAPE == "theater"  # the e2e tests pick fixed theater seats
    assert seeder.email("Fabián") == "fabian@ticketguard.test"
    assert len({seeder.email(n) for g in seeder.GROUPS for n in g}) == 12


def test_part_of_the_demo_venue_starts_occupied():
    zones, plan = catalog.venue("grand_stadium")
    every = {s["seat_id"] for z in zones for r in z["rows"] for s in r["seats"]}
    off = occupancy.occupied(zones, plan["stage"], "x")
    assert off < every and 0.2 < len(off) / len(every) < 0.5
    assert occupancy.occupied(zones, plan["stage"], "x") == off  # reproducible
    # Next to the stage (101, 118) and the cheapest (307-312) almost full; the end of the lowest tier, almost empty.
    share = {z["zone_id"]: sum(s["seat_id"] in off for r in z["rows"] for s in r["seats"])
             / sum(len(r["seats"]) for r in z["rows"]) for z in zones}
    assert min(share[i] for i in ("101", "118", "309", "310")) > 0.7
    assert max(share[i] for i in ("109", "110", "209", "210")) < 0.3
    assert all(any(s["seat_id"] not in off for s in r["seats"]) for z in zones for r in z["rows"])
