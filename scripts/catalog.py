"""catalog-service stub: publishes event.published and event.status_changed.

  bash scripts/run.sh catalog publish --venue-class C --name demo --opens-in 1200
  bash scripts/run.sh catalog status --event-id <uuid> --status ON_SALE
"""
import argparse
import asyncio
import math
import random
from bisect import bisect_left
from datetime import UTC, datetime, timedelta

from stubkit import iso, message, publish, stable_id

PRODUCER = "catalog-service"
OWNER_ID = stable_id("manager-1")
# class: (zones, rows per zone, seats per row, price of the first zone in cents)
# Grids of the load tests and the verifiers: do not change them.
LAYOUTS = {"C": (2, 20, 25, 80_000), "B": (4, 25, 50, 120_000)}


# --- Shaped venues (demo) --------------------------------------------------------------
# They simulate the plan that catalog would give: each seat has x, y (unit = distance between seats,
# y axis downwards). The coordinates only go to demo.json; event.published does not carry them.
# The seats of a row are numbered from left to right as seen from the seat.

AISLE = 1.0  # aisle between sections, in seats
ROW_STEP = 1.1  # distance between rows in the curved venues
DEMAND = (0.05, 0.9)  # part already taken in the least and the most wanted zone of a demo event


def _place(curve, samples: int = 400) -> list[tuple[float, float]]:
    """Places seats at distance 1 along curve(u), u in [0, 1], leaving half an aisle on each side."""
    points = [curve(i / samples) for i in range(samples + 1)]
    acc = [0.0]
    for a, b in zip(points, points[1:]):
        acc.append(acc[-1] + math.dist(a, b))
    count = int(acc[-1] - AISLE)
    seats = []
    for k in range(count):
        s = (acc[-1] - count) / 2 + 0.5 + k
        i = max(1, bisect_left(acc, s))
        f = (s - acc[i - 1]) / (acc[i] - acc[i - 1])
        (x0, y0), (x1, y1) = points[i - 1], points[i]
        seats.append((x0 + (x1 - x0) * f, y0 + (y1 - y0) * f))
    return seats


def _zone(zone_id: str, name: str, price: int, curves: list) -> dict:
    rows = []
    for r, curve in enumerate(curves, 1):
        row_id = f"{zone_id}-R{r:02}"
        rows.append({"row_id": row_id, "seats": [
            {"seat_id": f"{row_id}-S{k:02}", "number": k, "x": round(x, 2), "y": round(y, 2)}
            for k, (x, y) in enumerate(_place(curve), 1)]})
    return {"zone_id": zone_id, "name": name, "price": {"amount_minor": price, "currency": "MXN"}, "rows": rows}


def section_name(tier, number: int) -> str:
    """What people read: a letter for the floor and a number, A01 for the zone 101. The ids do not change."""
    return f"Section {chr(ord('A') + int(tier) - 1)}{number:02}"


def _line(y: float, width: int):
    half = (width + AISLE) / 2
    return lambda u: (-half + 2 * half * u, y)


def _arc(radius: float, start: float, end: float):
    """Arc of a circle centred on the origin; angles in degrees (90 = downwards)."""
    a, b = math.radians(start), math.radians(end)
    return lambda u: (radius * math.cos(a + (b - a) * u), radius * math.sin(a + (b - a) * u))


def _ellipse(rx: float, ry: float, start: float, end: float):
    a, b = math.radians(start), math.radians(end)
    return lambda u: (rx * math.cos(a + (b - a) * u), ry * math.sin(a + (b - a) * u))


def _theater() -> tuple[list, dict]:
    """Small square venue: stalls and balcony in a grid facing the stage (30 x 30 seats)."""
    width, rows, first = 30, 15, 6.0
    back = first + rows + 1.5  # cross aisle
    zones = [_zone("Z1", "Platea", 90_000, [_line(first + r, width) for r in range(rows)]),
             _zone("Z2", "Anfiteatro", 60_000, [_line(back + r, width) for r in range(rows)])]
    return zones, {"shape": "theater", "stage": [-12, 0, 24, 3.5], "focus": [0, 1.75]}


def _auditorium() -> tuple[list, dict]:
    """Medium fan-shaped venue (80° cone): curved rows that widen away from the stage."""
    first, rows = 16.0, 20
    tiers = [("P", "Platea", first, (160_000, 130_000)),
             ("M", "Mezzanine", first + rows * ROW_STEP + 1.5, (100_000, 80_000))]
    sectors = [("I", "left", 130, 104), ("C", "center", 104, 76), ("D", "right", 76, 50)]
    zones = []
    for prefix, tier, start, (center, side) in tiers:
        for code, where, a, b in sectors:
            zones.append(_zone(f"{prefix}{code}", f"{tier} {where}", center if code == "C" else side,
                               [_arc(start + r * ROW_STEP, a, b) for r in range(rows)]))
    return zones, {"shape": "auditorium", "stage": [-7, 8, 14, 3.5], "focus": [0, 9.75]}


def _stadium() -> tuple[list, dict]:
    """Large elliptical venue: two rings of stands around the field, with the stage at one end."""
    rows, sections = 12, 12
    field = (34.0, 22.0)
    rings = [("1", field[0] + 4, 150_000), ("2", field[0] + 4 + rows * ROW_STEP + 2, 85_000)]  # inferior, superior
    first, span = 210, 300 / sections  # no stands behind the stage (150°-210°)
    zones = []
    for digit, rx0, price in rings:
        for s in range(sections):
            a = first + s * span
            # Facing the field, right is the decreasing angle: it goes from the highest to the lowest.
            curves = [_ellipse(rx0 + r * ROW_STEP, rx0 - (field[0] - field[1]) + r * ROW_STEP, a + span, a)
                      for r in range(rows)]
            zones.append(_zone(f"{digit}{s + 1:02}", section_name(digit, s + 1), price, curves))
    plan = {"shape": "stadium", "stage": [-32, -8, 6, 16], "field": [0, 0, *field], "focus": [0, 0]}
    return zones, plan


def _grand_stadium() -> tuple[list, dict]:
    """The largest venue: exactly 20,000 seats in three tiers, built like the stadium. Six prices (the six zones of
    SAD 1.1): each tier has one for its sides and another for the end that faces the stage. Each is split into
    sections, which are the zones of the plan."""
    rows, sections = 18, 18
    field = (47.4, 30.8)
    tiers = [(220_000, 180_000), (140_000, 110_000), (80_000, 60_000)]  # (sides, end), from the lowest tier up
    first, span = 210, 300 / sections  # no stands behind the stage (150-210 degrees)
    zones = []
    for t, (sides, end) in enumerate(tiers):
        rx0 = field[0] + 4 + t * (rows * ROW_STEP + 2)
        for s in range(sections):
            a = first + s * span
            curves = [_ellipse(rx0 + r * ROW_STEP, rx0 - (field[0] - field[1]) + r * ROW_STEP, a + span, a)
                      for r in range(rows)]
            code = f"{t + 1}{s + 1:02}"
            zones.append(_zone(code, section_name(t + 1, s + 1), end if 6 <= s < 12 else sides, curves))
    plan = {"shape": "grand_stadium", "stage": [-45, -11, 8, 22], "field": [0, 0, *field], "focus": [0, 0]}
    return zones, plan


# shape: (builder, venue class)
VENUES = {"theater": (_theater, "C"), "auditorium": (_auditorium, "B"), "stadium": (_stadium, "A"),
          "grand_stadium": (_grand_stadium, "A")}


def venue(shape: str) -> tuple[list, dict]:
    """Zones with coordinates and data of the plan (stage, field, point the seats face)."""
    return VENUES[shape][0]()


def _grid(venue_class: str) -> list:
    zones, rows, seats, price = LAYOUTS[venue_class]
    return [{
        "zone_id": f"Z{z}", "name": f"Zone {z}",
        "price": {"amount_minor": price - 20_000 * (z - 1), "currency": "MXN"},
        "rows": [{
            "row_id": f"Z{z}-R{r:02}",
            "seats": [{"seat_id": f"Z{z}-R{r:02}-S{s:02}", "number": s}
                      for s in range(1, seats + 1)]}
            for r in range(1, rows + 1)]}
        for z in range(1, zones + 1)]


def _without_coordinates(zones: list) -> list:
    return [z | {"rows": [r | {"seats": [{"seat_id": s["seat_id"], "number": s["number"]} for s in r["seats"]]}
                          for r in z["rows"]]} for z in zones]


def demand(zones: list, stage: list) -> dict[str, float]:
    """Part of each zone already taken in the demo. People first buy next to the stage and the cheapest seats, so those
    zones start almost full and the rest almost empty: the occupancy map shows its whole gradient."""
    x, y, width, height = stage
    centre = (x + width / 2, y + height / 2)
    away, price = {}, {}
    for z in zones:
        seats = [s for r in z["rows"] for s in r["seats"]]
        middle = (sum(s["x"] for s in seats) / len(seats), sum(s["y"] for s in seats) / len(seats))
        away[z["zone_id"]] = math.dist(centre, middle)
        # The stub's zones carry the price; those of catalog-service, the default one.
        price[z["zone_id"]] = z["price"]["amount_minor"] if "price" in z else z["default_price_minor"]

    def low(values: dict, zone_id: str) -> float:  # 1 = the lowest of the venue, 0 = the highest
        least, most = min(values.values()), max(values.values())
        return (most - values[zone_id]) / (most - least) if most > least else 0.0

    least, most = DEMAND
    return {i: least + (most - least) * max(low(away, i) ** 2, 0.85 * low(price, i) ** 4) for i in away}


def occupied(zones: list, stage: list, seed: str) -> set[str]:
    """Seats already taken in the demo (an audience without friends, one each): they do not go on sale.
    Random but reproducible; each row keeps at least one seat (the contract does not allow empty rows)."""
    rng = random.Random(seed)
    taken = set()
    shares = demand(zones, stage)
    for z in zones:
        for r in z["rows"]:
            picked = [s["seat_id"] for s in r["seats"] if rng.random() < shares[z["zone_id"]]]
            taken.update(picked[:len(r["seats"]) - 1])
    return taken


def published(name: str, venue_class: str, sale_opens_at: datetime, shape: str | None = None,
              off_sale: set[str] = frozenset()) -> dict:
    """Data of event.published. With shape, the class and the zones come from the shaped venue;
    the seats of off_sale are not put on sale."""
    if shape:
        venue_class = VENUES[shape][1]
        zones = _without_coordinates(venue(shape)[0])
        zones = [z | {"rows": [r | {"seats": [s for s in r["seats"] if s["seat_id"] not in off_sale]}
                               for r in z["rows"]]} for z in zones]
    else:
        zones = _grid(venue_class)
    return {
        "event_id": stable_id(f"event-{name}"), "owner_id": OWNER_ID,
        "venue_id": stable_id(f"venue-{shape or venue_class}"), "name": name, "venue_class": venue_class,
        "sale_opens_at": iso(sale_opens_at), "starts_at": iso(sale_opens_at + timedelta(days=30)),
        "zones": zones}


def capacity(event: dict) -> int:
    return sum(len(r["seats"]) for z in event["zones"] for r in z["rows"])


def main() -> None:
    parser = argparse.ArgumentParser(prog="catalog")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("publish")
    p.add_argument("--venue-class", choices=LAYOUTS, default="C")
    p.add_argument("--name", required=True)
    p.add_argument("--opens-in", type=int, default=1200, help="seconds until sale_opens_at")
    s = sub.add_parser("status")
    s.add_argument("--event-id", required=True)
    s.add_argument("--status", choices=["ON_SALE", "PAUSED", "CANCELLED", "CLOSED"], required=True)
    s.add_argument("--opens-in", type=int, default=0)
    args = parser.parse_args()
    opens = datetime.now(UTC) + timedelta(seconds=args.opens_in)
    if args.cmd == "publish":
        kind, data = "event.published", published(args.name, args.venue_class, opens)
    else:
        kind = "event.status_changed"
        data = {"event_id": args.event_id, "status": args.status, "sale_opens_at": iso(opens)}
    envelope = message(kind, PRODUCER, data)
    asyncio.run(publish([envelope]))
    print(f"{kind} message_id={envelope.event_id} event_id={data['event_id']}")


if __name__ == "__main__":
    main()
