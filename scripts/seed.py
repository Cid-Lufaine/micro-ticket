"""Seed mínimo: evento C (1 000), evento B (5 000), usuarios con amigos y tokens.

Repetible: los identificadores son estables; cada ejecución publica mensajes nuevos, que los
consumidores deben aplicar de forma idempotente. Escribe scripts/out/seed.json y tokens.csv.
"""
import argparse
import asyncio
import csv
import json
from datetime import UTC, datetime, timedelta
from itertools import combinations

import catalog
import profile_stub
from stubkit import OUT, iso, message, publish, stable_id
from token_stub import make_token

GROUP = 6  # cada grupo son amigos entre sí: permite retenciones de 1 a 6 (R7)


def build(users: int, opens_in: int, now: datetime) -> tuple[list, dict, list]:
    opens = now + timedelta(seconds=opens_in)
    events = [catalog.published(n, c, opens) for n, c in (("demo-c", "C"), ("demo-b", "B"))]
    envelopes = [message("event.published", catalog.PRODUCER, e) for e in events]

    names = [f"user-{i:04}" for i in range(1, users + 1)]
    ids = {n: stable_id(n) for n in names}

    def befriend(a: str, b: str, since: datetime) -> None:
        data = profile_stub.friendship(ids[a], ids[b], since)
        envelopes.append(message("friendship.created", profile_stub.PRODUCER, data))

    for start in range(0, users, GROUP):
        for a, b in combinations(names[start:start + GROUP], 2):
            befriend(a, b, now - timedelta(days=30))
    # Amistad demasiado reciente (R4): para probar friendship_too_recent.
    recent = [names[0], names[GROUP]] if users > GROUP else None
    if recent:
        befriend(*recent, now)

    tokens = [(n, ids[n], make_token(ids[n])) for n in names]
    tokens.append(("manager-1", catalog.OWNER_ID, make_token(catalog.OWNER_ID, role="manager")))
    pending = stable_id("unverified-1")
    tokens.append(("unverified-1", pending, make_token(pending, verified=False)))
    manifest = {
        "generated_at": iso(now), "users": users, "friendships": len(envelopes) - len(events),
        "messages": len(envelopes), "recent_friendship": recent,
        "events": [{"name": e["name"], "event_id": e["event_id"], "venue_class": e["venue_class"],
                    "capacity": catalog.capacity(e), "sale_opens_at": e["sale_opens_at"]}
                   for e in events]}
    return envelopes, manifest, tokens


def main() -> None:
    parser = argparse.ArgumentParser(prog="seed")
    parser.add_argument("--users", type=int, default=5000)
    parser.add_argument("--opens-in", type=int, default=1200, help="segundos hasta la apertura")
    args = parser.parse_args()
    if not 1 <= args.users <= 100_000:
        parser.error("--users debe estar entre 1 y 100000")
    envelopes, manifest, tokens = build(args.users, args.opens_in, datetime.now(UTC))
    asyncio.run(publish(envelopes))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "seed.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    with (OUT / "tokens.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["name", "user_id", "token"])
        writer.writerows(tokens)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
