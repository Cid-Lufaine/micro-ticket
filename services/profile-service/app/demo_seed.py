"""Demo data only: the demo's friendships, dated in the past.

R4 asks a friendship to exist 24 h before the sale opens, and the demo's sales open minutes after start-up, so
friendships made through the API at start-up could not be used. This command writes them in profile-service's
own database dated --since-days ago (for `friends`, >= 24 h eligible) and --recent-hours ago (for
`recent_friends`, < 24 h too recent so R4 blocking can also be tested), publishing `friendship.created`
through the outbox like an accepted request.

Run by the one-shot `profile-demo-seed` container after the seeder, which writes the friend lists to demo.json.
Never part of a real deployment. Idempotent: an existing friendship is left as is.

  python -m app.demo_seed /demo/demo.json [--since-days 30] [--recent-hours 4]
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


def pairs_from_demo(demo: dict, field: str = "friends") -> set[tuple[uuid.UUID, uuid.UUID]]:
    """Ordered pairs (user_a_id < user_b_id), as the table stores them."""
    pairs = set()
    for person in demo["profiles"]:
        for friend in person.get(field, []):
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


async def main(path: Path, since_days: int, recent_hours: int = 4) -> None:
    from app.db import background, background_sessions  # settings are read only when run

    demo = json.loads(path.read_text(encoding="utf-8"))
    pairs = pairs_from_demo(demo, "friends")
    recent_pairs = pairs_from_demo(demo, "recent_friends") - pairs
    now = datetime.now(timezone.utc).replace(microsecond=0)
    since = now - timedelta(days=since_days)
    recent_since = now - timedelta(hours=recent_hours)
    async with background_sessions() as session:
        created = await seed_friendships(session, pairs, since)
        created_recent = await seed_friendships(session, recent_pairs, recent_since) if recent_pairs else 0
    await background.dispose()
    print(
        f"Demo friendships: {created} eligible created ({len(pairs) - created} already present, since {_iso(since)}); "
        f"{created_recent} recent (<24h) created ({len(recent_pairs) - created_recent} already present, since {_iso(recent_since)})."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m app.demo_seed")
    parser.add_argument("demo", type=Path)
    parser.add_argument("--since-days", type=int, default=30)
    parser.add_argument("--recent-hours", type=int, default=4)
    args = parser.parse_args()
    asyncio.run(main(args.demo, args.since_days, args.recent_hours))
