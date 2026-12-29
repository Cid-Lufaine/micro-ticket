"""New event for a scenario. Usage: prepare.py <class> [--closed]; prints its id.

  prepare.py status <event> <status>   changes the status of the sale
"""
import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import catalog
from stubkit import iso, message, publish


async def status(event: str, value: str) -> None:
    await publish([message("event.status_changed", catalog.PRODUCER, {
        "event_id": event, "status": value, "sale_opens_at": iso(datetime.now(UTC))})])


async def main(args: list[str]) -> None:
    if args[0] == "status":
        await status(*args[1:3])
        return
    data = catalog.published(f"load-{uuid.uuid4().hex[:8]}", args[0], datetime.now(UTC))
    await publish([message("event.published", catalog.PRODUCER, data)])
    if "--closed" not in args:  # closed: joining the queue is possible, but nobody is admitted
        await status(data["event_id"], "ON_SALE")
    out = Path("/load/results/run")
    out.mkdir(parents=True, exist_ok=True)
    (out / "event.json").write_text(json.dumps({
        "event_id": data["event_id"],
        "rows": [[s["seat_id"] for s in r["seats"]] for z in data["zones"] for r in z["rows"]]}))
    print(data["event_id"])


asyncio.run(main(sys.argv[1:]))
