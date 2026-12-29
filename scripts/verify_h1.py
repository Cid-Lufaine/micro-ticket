"""Milestone H1 against the deployed stack, over HTTP (api-gateway) and RabbitMQ. It does not read redis-queue.

  bash scripts/run.sh verify-h1

A new class C event in each run (cancelled at the end). The expected limits are passed as
arguments and must match those of the stack (.env).
"""
import argparse
import asyncio
import json
import os
import random
import socket
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import aio_pika

import catalog
from stubkit import iso, message, publish, stable_id
from token_stub import make_token

GATEWAY = os.environ.get("GATEWAY_URL", "http://api-gateway:8080")
CAPACITY = 1000
USERS = 3 * CAPACITY
PRODUCER = "reservation-service"
samples: dict[str, list[float]] = {}


def check(ok: bool, text: str) -> None:
    if not ok:
        raise SystemExit(f"FAILED: {text}")
    print(f"OK  {text}", flush=True)


def p95(name: str) -> float:
    values = sorted(samples[name])
    return values[int(len(values) * 0.95)] * 1000


def ms(text: str) -> int:
    return round(datetime.fromisoformat(text).timestamp() * 1000)


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> dict:
        return json.loads(self.body)


class Client:
    """Minimal HTTP/1.1 with persistent connections: with a general client, the queue of its pool
    (not the service) dominated the measured latency."""

    def __init__(self, event: str, limit: int):
        self.base = f"/v1/queues/{event}/entries"
        self.host, _, self.port = GATEWAY.removeprefix("http://").partition(":")
        # The requests of an account alternate between gateway instances, as Traefik does:
        # the limit per account belongs to each instance (IMP-26).
        found = socket.getaddrinfo(self.host, int(self.port or 80), socket.AF_INET,
                                   socket.SOCK_STREAM)
        self.addresses = sorted({address[0] for *_, address in found})
        self.idle = [asyncio.LifoQueue() for _ in self.addresses]
        for i in range(max(limit, len(self.idle))):
            self.idle[i % len(self.idle)].put_nowait(None)
        self.turn: dict[str, int] = {}
        self.tokens: dict[str, str] = {}

    async def call(self, name: str, method: str, user: str, path: str = "") -> Reply:
        return await self.send(name, method, self.base + path, user)

    async def send(self, name: str, method: str, path: str, user: str, body: bytes = b"",
                   headers: dict[str, str] | None = None) -> Reply:
        if user not in self.tokens:
            self.tokens[user] = make_token(user)
        extra = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())
        request = (f"{method} {path} HTTP/1.1\r\nHost: {self.host}\r\n{extra}"
                   f"Authorization: Bearer {self.tokens[user]}\r\n"
                   f"Content-Length: {len(body)}\r\n\r\n").encode() + body
        instance = self.turn.get(user, 0)
        self.turn[user] = (instance + 1) % len(self.addresses)
        connection = await self.idle[instance].get()
        try:
            if connection is None:
                connection = await asyncio.open_connection(
                    self.addresses[instance], int(self.port or 80))
            reader, writer = connection
            start = time.perf_counter()
            writer.write(request)
            async with asyncio.timeout(30):
                head = (await reader.readuntil(b"\r\n\r\n")).decode().split("\r\n")
                headers = {k.lower(): v for k, _, v in (h.partition(": ") for h in head[1:] if h)}
                body = await reader.readexactly(int(headers.get("content-length", 0)))
            samples.setdefault(name, []).append(time.perf_counter() - start)
        except BaseException:
            connection = None
            raise
        finally:
            self.idle[instance].put_nowait(connection)
        return Reply(int(head[0].split()[1]), headers, body)

    async def join(self, user: str, name: str = "join") -> Reply:
        return await self.call(name, "POST", user)

    async def read(self, user: str, entry: str, name: str = "read") -> dict:
        r = await self.call(name, "GET", user, f"/{entry}")
        if r.status != 200:
            raise SystemExit(f"FAILED: GET answered {r.status}: {r.body!r}")
        return r.json()


class Admissions:
    """admission.* messages of the event, in its own temporary queue."""

    def __init__(self, event: str):
        self.event, self.granted, self.ended = event, {}, {}

    async def start(self) -> None:
        self.connection = await aio_pika.connect(os.environ["RABBITMQ_URL"])
        channel = await self.connection.channel()
        queue = await channel.declare_queue(exclusive=True, auto_delete=True)
        for key in ("admission.granted", "admission.ended"):
            await queue.bind("ticketguard.events", key)
        await queue.consume(self.on_message, no_ack=True)

    async def on_message(self, msg) -> None:
        envelope = json.loads(msg.body)
        if envelope["data"]["event_id"] == self.event:
            target = self.granted if envelope["type"] == "admission.granted" else self.ended
            target[envelope["event_id"]] = envelope

    def peak_active(self) -> int:
        """Maximum of simultaneous active passes; at the same instant, the end of the previous one first."""
        steps = sorted([(ms(e["occurred_at"]), 1) for e in self.granted.values()]
                       + [(ms(e["occurred_at"]), -1) for e in self.ended.values()])
        active = peak = 0
        for _, delta in steps:
            active += delta
            peak = max(peak, active)
        return peak

    def peak_rate(self) -> int:
        """Maximum admitted in any 1 s window."""
        times = sorted(ms(e["occurred_at"]) for e in self.granted.values())
        return max(sum(t <= x < t + 1000 for x in times) for t in times)


async def eventually(condition, timeout: float, text: str) -> None:
    deadline = time.monotonic() + timeout
    while not await condition():
        if time.monotonic() > deadline:
            raise SystemExit(f"FAILED: timed out: {text}")
        await asyncio.sleep(0.2)


async def verify(rate: int, cap: int, concurrency: int) -> None:
    name = f"h1-{uuid.uuid4().hex[:8]}"
    data = catalog.published(name, "C", datetime.now(UTC) + timedelta(minutes=10))
    event = data["event_id"]
    users = [stable_id(f"user-{i:04}") for i in range(1, USERS + 1)]
    extra = stable_id(f"user-{USERS + 1:04}")

    async def status(value: str) -> None:
        await publish([message("event.status_changed", catalog.PRODUCER, {
            "event_id": event, "status": value, "sale_opens_at": iso(datetime.now(UTC))})])

    watch = Admissions(event)
    await watch.start()
    c = Client(event, concurrency)
    r = await c.join(extra, "others")
    check(r.status == 404, "event not published: 404 event_not_found")
    await publish([message("event.published", catalog.PRODUCER, data)])

    async def opened() -> bool:
        return (await c.join(users[0], "others")).status in (200, 202)

    await eventually(opened, 15, "the queue did not open")

    # 1. Nobody has two entries: each user joins from two devices at once.
    twice = [u for u in users for _ in range(2)]
    random.shuffle(twice)
    start = time.perf_counter()
    answers = list(zip(twice, await asyncio.gather(*(c.join(u) for u in twice)), strict=True))
    seconds = time.perf_counter() - start
    codes = [r.status for _, r in answers]
    created = codes.count(202)
    check(set(codes) == {200, 202} and created == USERS - 1,
          f"{len(twice)} simultaneous joins of {USERS} users: one entry per user "
          f"({len(twice) / seconds:.0f}/s)")
    entries: dict[str, set] = {}
    for u, r in answers:
        entries.setdefault(u, set()).add(r.json()["entry_id"])
    check(all(len(ids) == 1 for ids in entries.values())
          and len({next(iter(i)) for i in entries.values()}) == USERS,
          "with no duplicated or shared entries")
    ids = {u: next(iter(i)) for u, i in entries.items()}

    # 2. User 3,001 receives queue_full.
    r = await c.join(extra, "queue full")
    check(r.status == 503 and r.json()["code"] == "queue_full"
          and int(r.headers["retry-after"]) > 0,
          f"user {USERS + 1}: 503 queue_full with Retry-After {r.headers.get("retry-after")}")
    full = await asyncio.gather(*(
        c.join(stable_id(f"late-{i}"), "queue full") for i in range(200)))
    check(all(r.json()["code"] == "queue_full" for r in full), "200 more users: queue_full")

    # 3. The position is kept on refresh (GET and repeated POST).
    first = dict(zip(users, await asyncio.gather(*(c.read(u, ids[u]) for u in users)),
                     strict=True))
    check(sorted(b["position"] for b in first.values()) == list(range(1, USERS + 1)),
          f"positions 1..{USERS} without gaps or repetitions")
    again = await asyncio.gather(*(c.join(u, "refresh") for u in users))
    check(all(r.status == 200 and r.json() == first[u]
              for u, r in zip(users, again, strict=True)),
          "on refresh: same entry and same position for everybody")

    # 4. Admission: everybody polls as poll_after says until the cap is full.
    await status("ON_SALE")
    expected = min(cap, USERS)
    last, stop, backwards, polls = dict(first), asyncio.Event(), [], 0

    async def follow(user: str) -> None:
        nonlocal polls
        await asyncio.sleep(random.random() * last[user]["poll_after"])
        while not stop.is_set():
            body = await c.read(user, ids[user], "poll")
            polls += 1
            if body["status"] != "WAITING":
                last[user] = body
                return
            if body["position"] > last[user]["position"]:
                backwards.append(user)
            last[user] = body
            await asyncio.sleep(body["poll_after"])

    start = time.perf_counter()
    followers = [asyncio.create_task(follow(u)) for u in users]

    async def filled() -> bool:
        for task in followers:
            if task.done() and task.exception():
                raise task.exception()
        return len(watch.granted) >= expected

    await eventually(filled, expected / rate * 3 + 30, f"{expected} admitidos")
    filled_in = time.perf_counter() - start
    await asyncio.sleep(12)  # with the cap full nobody else may enter
    polled = time.perf_counter() - start
    stop.set()
    await asyncio.gather(*followers)
    check(len(watch.granted) == expected,
          f"{expected} admitted in {filled_in:.1f} s and nobody else in 12 s: cap {cap}")
    check(watch.peak_rate() <= rate,
          f"at most {watch.peak_rate()} admitted in any second: rate {rate}/s")
    check(not backwards, f"nobody went back ({polls} polls, {polls / polled:.0f}/s)")
    admitted = {e["data"]["user_id"]: e["data"] for e in watch.granted.values()}
    check({first[u]["position"] for u in admitted} == set(range(1, expected + 1)),
          f"admitted in arrival order: positions 1..{expected}")
    for u in users:
        last[u] = await c.read(u, ids[u], "others") if u in admitted else last[u]
    check(all(last[u]["status"] == "ADMITTED" and last[u]["admission_pass"] == d["pass_id"]
              for u, d in admitted.items())
          and len({d["pass_id"] for d in admitted.values()}) == expected,
          "one pass per admitted user, the same as in admission.granted")
    r = await c.join(extra, "queue full")
    check(r.json().get("code") == "queue_full",
          f"user {USERS + 1} still receives queue_full (the admitted count)")

    # 5. hold.closed: a pass that is not valid does nothing (D6); PAID frees the place.
    sample = list(admitted.items())[:20]

    def closed(user: str, pass_id: str):
        return message("hold.closed", PRODUCER, {
            "hold_id": str(uuid.uuid4()), "event_id": event, "user_id": user,
            "pass_id": pass_id, "reason": "PAID", "counts_as_attempt": False, "attempts": 0})

    await publish([closed(u, "a-pass-that-is-not-valid") for u, _ in sample])
    await asyncio.sleep(3)
    check(not watch.ended and len(watch.granted) == expected,
          "D6: 20 hold.closed with another pass_id have no effect")
    await publish([closed(u, d["pass_id"]) for u, d in sample])

    async def replaced() -> bool:
        return len(watch.ended) >= 20 and len(watch.granted) >= expected + 20

    await eventually(replaced, 15, "replacement of 20 passes")
    await asyncio.sleep(2)
    check(len(watch.ended) == 20 and len(watch.granted) == expected + 20
          and {e["data"]["reason"] for e in watch.ended.values()} == {"PAID"},
          "20 PAID free 20 places and the next 20 enter")
    check(watch.peak_active() <= cap and watch.peak_rate() <= rate,
          f"active passes: at most {watch.peak_active()}, cap {cap}")
    r = await c.join(extra, "others")
    check(r.status == 202, f"with free places, user {USERS + 1} enters")

    # 6. Cancellation.
    await status("CANCELLED")

    async def all_ended() -> bool:
        return len(watch.ended) >= len(watch.granted)

    await eventually(all_ended, 30, "end of every pass")

    async def drained() -> bool:
        return (await c.read(users[0], ids[users[0]], "others"))["status"] in ("DONE", "LEFT")

    await eventually(drained, 15, "closing of the queue")
    check({e["data"]["reason"] for e in watch.ended.values()} == {"PAID", "EVENT_CANCELLED"},
          f"CANCELLED ends the passes ({len(watch.ended)} in total)")
    await watch.connection.close()

    print("\np95 latency (ms) and samples:")
    for key in ("join", "read", "refresh", "poll", "queue full"):
        print(f"  {key:<11} {p95(key):7.1f}  ({len(samples[key])})")
    check(p95("poll") <= 200 and p95("queue full") <= 200,
          "M14/M15: p95 of polling and of queue full ≤ 200 ms")
    print("H1 verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="verify_h1")
    parser.add_argument("--rate", type=int, default=int(os.environ.get("ADMISSION_RATE_PER_SEC", 50)))
    parser.add_argument("--cap", type=int,
                        default=int(os.environ.get("ADMISSION_CAP_ACTIVE_PASSES", 1000)))
    parser.add_argument("--concurrency", type=int, default=50)
    args = parser.parse_args()
    asyncio.run(verify(args.rate, args.cap, args.concurrency))
