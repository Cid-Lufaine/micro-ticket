"""Seat layouts of the venue shapes (theater, auditorium, stadium, grand stadium).

Each seat carries x, y in seat-spacing units (y grows away from the stage). Seats in a row are numbered
left to right as seen from the seat. The coordinates are only for drawing the plan: event.published
carries seat_id and number.

The same geometry exists in scripts/catalog.py (the catalog stub used to test the sale in isolation);
keep both in step.
"""
import math
from bisect import bisect_left

AISLE = 1.0  # aisle between sections, in seats
ROW_STEP = 1.1  # spacing between rows of curved venues

# shape -> venue class (SAD 1.1: A large, B medium, C small)
SHAPE_CLASS = {"grand_stadium": "A", "stadium": "A", "auditorium": "B", "theater": "C"}


def _place(curve, samples: int = 400) -> list[tuple[float, float]]:
    """Spaces seats 1 apart along curve(u), u in [0, 1], leaving half an aisle at each end."""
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
    return {"zone_id": zone_id, "name": name, "default_price_minor": price, "rows": rows}


def section_name(tier, number: int) -> str:
    """What people read: a letter for the floor and a number, A01 for the zone 101. The ids do not change."""
    return f"Section {chr(ord('A') + int(tier) - 1)}{number:02}"


def _line(y: float, width: int):
    half = (width + AISLE) / 2
    return lambda u: (-half + 2 * half * u, y)


def _arc(radius: float, start: float, end: float):
    """Circle arc centred on the origin; angles in degrees (90 = down)."""
    a, b = math.radians(start), math.radians(end)
    return lambda u: (radius * math.cos(a + (b - a) * u), radius * math.sin(a + (b - a) * u))


def _ellipse(rx: float, ry: float, start: float, end: float):
    a, b = math.radians(start), math.radians(end)
    return lambda u: (rx * math.cos(a + (b - a) * u), ry * math.sin(a + (b - a) * u))


def _theater() -> tuple[list, dict]:
    """Small square hall: stalls and balcony in a grid facing the stage (30 x 30 seats)."""
    width, rows, first = 30, 15, 6.0
    back = first + rows + 1.5  # cross aisle
    zones = [_zone("Z1", "Stalls", 90_000, [_line(first + r, width) for r in range(rows)]),
             _zone("Z2", "Balcony", 60_000, [_line(back + r, width) for r in range(rows)])]
    return zones, {"shape": "theater", "stage": [-12, 0, 24, 3.5], "focus": [0, 1.75]}


def _auditorium() -> tuple[list, dict]:
    """Medium fan-shaped hall (80 degree cone): arc rows that widen away from the stage."""
    first, rows = 16.0, 20
    tiers = [("P", "Stalls", first, (160_000, 130_000)),
             ("M", "Mezzanine", first + rows * ROW_STEP + 1.5, (100_000, 80_000))]
    sectors = [("L", "left", 130, 104), ("C", "centre", 104, 76), ("R", "right", 76, 50)]
    zones = []
    for prefix, tier, start, (centre, side) in tiers:
        for code, where, a, b in sectors:
            zones.append(_zone(f"{prefix}{code}", f"{tier} {where}", centre if code == "C" else side,
                               [_arc(start + r * ROW_STEP, a, b) for r in range(rows)]))
    return zones, {"shape": "auditorium", "stage": [-7, 8, 14, 3.5], "focus": [0, 9.75]}


def _stadium() -> tuple[list, dict]:
    """Large elliptical venue: two tiers of stands around the field, with the stage at one end."""
    rows, sections = 12, 12
    field = (34.0, 22.0)
    rings = [("1", field[0] + 4, 150_000), ("2", field[0] + 4 + rows * ROW_STEP + 2, 85_000)]  # lower, upper
    first, span = 210, 300 / sections  # no stands behind the stage (150-210 degrees)
    zones = []
    for digit, rx0, price in rings:
        for s in range(sections):
            a = first + s * span
            # Facing the field, right is the decreasing angle: walk from the larger to the smaller.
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


def outline(rows: list) -> list[list[float]]:
    """Polygon around a zone, to draw it without its seats: along its first row and back along the last one."""
    def along(seats: list) -> list[list[float]]:
        steps = min(6, len(seats) - 1)
        return [[seats[round(i * (len(seats) - 1) / steps) if steps else 0][k] for k in ("x", "y")]
                for i in range(steps + 1)]
    return along(rows[0]["seats"]) + along(rows[-1]["seats"])[::-1]


_BUILDERS = {"theater": _theater, "auditorium": _auditorium, "stadium": _stadium,
             "grand_stadium": _grand_stadium}


def build(shape: str) -> tuple[list, dict]:
    """Zones with coordinates, and the plan data (stage, field, the point the seats face)."""
    return _BUILDERS[shape]()
