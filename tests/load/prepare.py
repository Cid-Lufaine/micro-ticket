"""New event for a scenario. Usage: prepare.py <class> [--closed]; prints its id.

  prepare.py --catalog                  the event is created in catalog-service by a manager (E7 reads it there)
  prepare.py end                        cancels the last event
  prepare.py status <event> <status>   changes the status of the sale
"""
import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import catalog
import requests
from stubkit import iso, message, publish
from token_stub import make_token

CATALOG = "http://catalog-service:8000"
MANAGER = "00000000-0000-4000-8000-0000000000e7"
RUN = Path("/load/results/run")


async def status(event: str, value: str) -> None:
    await publish([message("event.status_changed", catalog.PRODUCER, {
        "event_id": event, "status": value, "sale_opens_at": iso(datetime.now(UTC))})])


def manager(method: str, path: str, body: dict | None = None) -> requests.Response:
    return requests.request(method, f"{CATALOG}/v1/manager/events{path}", json=body, timeout=10,
                            headers={"Authorization": f"Bearer {make_token(MANAGER, role='manager')}"})


def catalog_event() -> None:
    venue = next(v for v in requests.get(f"{CATALOG}/v1/venues", timeout=10).json()["items"] if v["shape"] == "auditorium")
    plan = requests.get(f"{CATALOG}/v1/venues/{venue['id']}/plan", timeout=10).json()
    now = datetime.now(UTC)
    for days in range(400, 900):  # R13: one event per venue and day
        starts = now + timedelta(days=days)
        r = manager("POST", "", {
            "venue_id": venue["id"], "title": "Load E7", "genre": "rock", "starts_at": iso(starts),
            "event_date": (starts - timedelta(hours=6)).date().isoformat(), "sale_opens_at": iso(now),
            "queue_opens_at": iso(now), "cancellation_window_hours": 48,
            "prices": [{"zone_id": z["zone_id"], "amount_minor": z["default_price_minor"]} for z in plan["zones"]]})
        if r.status_code != 409:
            break
    r.raise_for_status()
    event = r.json()["id"]
    manager("POST", f"/{event}/publish").raise_for_status()
    zones = requests.get(f"{CATALOG}/v1/events/{event}/plan", timeout=10).json()["zones"]
    save(event, zones, catalog=True)


def save(event: str, zones: list[dict], **extra) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / "event.json").write_text(json.dumps({"event_id": event, **extra, "rows": [
        [s["seat_id"] for s in r["seats"]] for z in zones for r in z["rows"]]}))
    print(event)


async def main(args: list[str]) -> None:
    if args[0] == "status":
        await status(*args[1:3])
        return
    if args[0] == "end":
        event = json.loads((RUN / "event.json").read_text())
        if event.get("catalog"):
            manager("POST", f"/{event['event_id']}/cancel").raise_for_status()
        else:
            await status(event["event_id"], "CANCELLED")
        return
    if args[0] == "--catalog":
        catalog_event()
        return
    data = catalog.published(f"load-{uuid.uuid4().hex[:8]}", args[0], datetime.now(UTC))
    await publish([message("event.published", catalog.PRODUCER, data)])
    if "--closed" not in args:  # closed: joining the queue is possible, but nobody is admitted
        await status(data["event_id"], "ON_SALE")
    save(data["event_id"], data["zones"])


asyncio.run(main(sys.argv[1:]))
