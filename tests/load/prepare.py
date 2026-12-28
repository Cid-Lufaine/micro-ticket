"""Evento nuevo para un escenario. Uso: prepare.py <clase> [--closed]; imprime su id.

  prepare.py status <evento> <estado>   cambia el estado de la venta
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
    if "--closed" not in args:  # cerrada: se puede hacer fila, pero no se admite
        await status(data["event_id"], "ON_SALE")
    out = Path("/load/results/run")
    out.mkdir(parents=True, exist_ok=True)
    (out / "event.json").write_text(json.dumps({
        "event_id": data["event_id"],
        "rows": [[s["seat_id"] for s in r["seats"]] for z in data["zones"] for r in z["rows"]]}))
    print(data["event_id"])


asyncio.run(main(sys.argv[1:]))
