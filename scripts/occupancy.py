"""Which seats of a demo event start taken. Shared by seeder.py and seed_events_tickets.py; standard library only,
because the second one runs outside the containers.

Only the scripts use it: an event that a manager creates in the web client starts empty."""
import math
import random

DEMAND = (0.05, 0.9)  # part already taken in the least and the most wanted zone of a demo event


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
