"""Demo data only: the demo's friendships, dated in the past.

R4 asks a friendship to exist 24 h before the sale opens, and the demo's sales open minutes after start-up, so
friendships made through the API at start-up could not be used. This command writes them in profile-service's
own database dated --since-days ago and publishes friendship.created through the outbox, like an accepted request.

Run by the one-shot `profile-demo-seed` container after the seeder, which writes the friend lists to demo.json
(each profile's `friends`). Never part of a real deployment. Idempotent: an existing friendship is left as is.

  python -m app.demo_seed /demo/demo.json [--since-days 30]
"""
import argparse
import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.friend_service import _iso, _publish

INSERT = text(
    "INSERT INTO friendships (friendship_id, user_a_id, user_b_id, since) VALUES (:id, :a, :b, :since) "
    "ON CONFLICT (user_a_id, user_b_id) DO NOTHING RETURNING friendship_id")


def pairs_from_demo(demo: dict) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """Ordered pairs (user_a_id < user_b_id), as the table stores them."""
    pairs = set()
    for person in demo["profiles"]:
        for friend in person.get("friends", []):
            a, b = sorted((uuid.UUID(person["user_id"]), uuid.UUID(friend)))
            if a != b:
                pairs.add((a, b))
    return pairs


async def seed_friendships(session: AsyncSession, pairs: set, since: datetime) -> int:
    """Creates the missing friendships in one transaction; returns how many were new."""
    created = 0
    async with session.begin():
        for a, b in sorted(pairs):
            new = await session.scalar(INSERT, {"id": uuid.uuid4(), "a": a, "b": b, "since": since})
            if new is not None:
                created += 1
                await _publish(session, "friendship.created",
                               {"user_id": str(a), "friend_id": str(b), "since": _iso(since)})
    return created


async def main(path: Path, since_days: int) -> None:
    from app.db import background, background_sessions  # settings are read only when run

    pairs = pairs_from_demo(json.loads(path.read_text(encoding="utf-8")))
    since = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=since_days)
    async with background_sessions() as session:
        created = await seed_friendships(session, pairs, since)
    await background.dispose()
    print(f"Demo friendships: {created} created, {len(pairs) - created} already present (since {_iso(since)}).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m app.demo_seed")
    parser.add_argument("demo", type=Path)
    parser.add_argument("--since-days", type=int, default=30)
    args = parser.parse_args()
    asyncio.run(main(args.demo, args.since_days))
