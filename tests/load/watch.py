"""Records the admission.* of an event in a JSONL file. Usage: watch.py <event> <file>."""
import asyncio
import json
import os
import sys

import aio_pika


async def main(event: str, path: str) -> None:
    connection = await aio_pika.connect(os.environ["RABBITMQ_URL"])
    channel = await connection.channel()
    queue = await channel.declare_queue(exclusive=True, auto_delete=True)
    for key in ("admission.granted", "admission.ended"):
        await queue.bind("ticketguard.events", key)
    with open(path, "a", buffering=1) as out:
        async for m in queue.iterator(no_ack=True):
            e = json.loads(m.body)
            if e["data"]["event_id"] == event:
                out.write(json.dumps({"id": e["event_id"], "type": e["type"], "at": e["occurred_at"],
                                      "reason": e["data"].get("reason")}) + "\n")


asyncio.run(main(*sys.argv[1:3]))
