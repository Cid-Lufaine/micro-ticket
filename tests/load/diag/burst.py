"""Load of the diagnosis: bursts of 200 and a constant pace of 50/s through api-gateway. Prints JSON."""
import asyncio
import json
import os
import sys
import time
import uuid
from datetime import UTC, datetime

sys.path.insert(0, "/scripts")
os.chdir("/scripts")
import catalog  # noqa: E402
import verify_h1  # noqa: E402
from stubkit import stable_id  # noqa: E402
from verify_h2 import Event, row  # noqa: E402

RUN = uuid.uuid4().hex[:6]


def pct(values, q):
    values = sorted(values)
    return round(values[min(len(values) - 1, int(len(values) * q))] * 1000)


async def admit(e, users):
    """Like Event.admit, but with spaced polls: at 0.3 s, 900 users saturated the queue."""
    deadline = time.monotonic() + 60 + len(users) / 50
    while (await e.http.join(users[0])).status not in (200, 202):
        if time.monotonic() > deadline:
            raise SystemExit("FAILED: event not published")
        await asyncio.sleep(0.5)
    await asyncio.gather(*(e.join(u) for u in users))

    async def one(i, user):
        await asyncio.sleep(i / 50)  # admission rate
        while e.entries[user]["status"] != "ADMITTED":
            if time.monotonic() > deadline:
                raise SystemExit(f"FAILED: no admission: {e.entries[user]}")
            await asyncio.sleep(2)
            e.entries[user] = await e.entry(user)
        while True:
            r = await e.hold(user, [], [], name="probe")
            code = r.json()["code"]
            if code == "seats_not_contiguous":
                return
            if code not in ("admission_not_ready", "sale_not_open") \
                    or time.monotonic() > deadline:
                raise SystemExit(f"FAILED: the probe answered {r.status} {code}")
            await asyncio.sleep(2)

    await asyncio.gather(*(one(i, u) for i, u in enumerate(users)))


async def ready(label, n):
    e = Event(label, 200)
    e.data = catalog.published(f"diag-{RUN}-{label}", "B", datetime.now(UTC))
    e.id = e.data["event_id"]
    e.http = verify_h1.Client(e.id, 200)
    await e.open()
    users = [stable_id(f"diag-{RUN}-{label}-{i}") for i in range(n)]
    await admit(e, users)
    await asyncio.sleep(12)  # refill of the limit per account and drain of the outbox
    return e, users


async def fire(name, e, calls, interval=0.0):
    """interval=0: all at once."""
    async def one(i, user, seats):
        await asyncio.sleep(i * interval)
        t = time.perf_counter()
        r = await e.hold(user, seats)
        return time.perf_counter() - t, r

    start, cpu, since = time.perf_counter(), time.process_time(), time.time()
    got = await asyncio.gather(*(one(i, u, s) for i, (u, s) in enumerate(calls)))
    wall = time.perf_counter() - start
    times = [t for t, _ in got]
    codes = {}
    for _, r in got:
        k = str(r.status if r.status < 400 else r.json()["code"])
        codes[k] = codes.get(k, 0) + 1
    print(json.dumps({"name": name, "n": len(got), "codes": codes, "since": since,
                      "until": time.time(), "wall_s": round(wall, 2),
                      "p50": pct(times, .5), "p95": pct(times, .95), "max": pct(times, 1),
                      "client_cpu_pct": round((time.process_time() - cpu) / wall * 100)}), flush=True)


async def main():
    n = 200
    e, u = await ready("block", n)
    await fire("burst_same_block", e, [(x, [row(1)[0]]) for x in u])
    await e.status("CANCELLED")
    e, u = await ready("different", n)
    seats = [f"Z{z}-R{r:02}-S{s:02}" for z in range(1, 5) for r in (1, 2) for s in range(1, 26)]
    await fire("burst_different", e, [(x, [s]) for x, s in zip(u, seats, strict=True)])
    await e.status("CANCELLED")
    n = 900  # 18 s at 50/s, below the cap of 1,000 passes
    e, u = await ready("pace", n)
    seats = [f"Z{z}-R{r:02}-S{s:02}" for z in range(1, 5) for r in range(1, 26)
             for s in range(1, 51)][:n]
    await fire("ritmo_50_s", e, [(x, [s]) for x, s in zip(u, seats, strict=True)], 0.02)
    await e.status("CANCELLED")


asyncio.run(main())
