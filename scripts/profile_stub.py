"""Stub de profile-service: publica friendship.created y friendship.removed.

  bash scripts/run.sh profile created --user <uuid> --friend <uuid> [--hours-ago 720]
"""
import argparse
import asyncio
from datetime import UTC, datetime, timedelta

from stubkit import iso, message, publish

PRODUCER = "profile-service"


def friendship(user: str, friend: str, since: datetime) -> dict:
    return {"user_id": user, "friend_id": friend, "since": iso(since)}


def main() -> None:
    parser = argparse.ArgumentParser(prog="profile")
    parser.add_argument("action", choices=["created", "removed"])
    parser.add_argument("--user", required=True)
    parser.add_argument("--friend", required=True)
    parser.add_argument("--hours-ago", type=float, default=720,
                        help="antigüedad; debe superar 24 h antes de la apertura (R4)")
    args = parser.parse_args()
    if args.user == args.friend:
        parser.error("--user y --friend deben ser distintos")
    since = datetime.now(UTC) - timedelta(hours=args.hours_ago)
    envelope = message(f"friendship.{args.action}", PRODUCER,
                       friendship(args.user, args.friend, since))
    asyncio.run(publish([envelope]))
    print(f"friendship.{args.action} message_id={envelope.event_id}")


if __name__ == "__main__":
    main()
