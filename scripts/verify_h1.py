"""Hito H1 contra el stack desplegado, por HTTP (api-gateway) y RabbitMQ. No lee redis-queue.

  bash scripts/run.sh verify-h1

Evento C nuevo en cada ejecución (se cancela al final). Los límites esperados se pasan por
argumento y deben coincidir con los del stack (.env).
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
        raise SystemExit(f"FALLO: {text}")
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
    """HTTP/1.1 mínimo con conexiones persistentes: con un cliente general, la cola de su pool
    (no el servicio) dominaba la latencia medida."""

    def __init__(self, event: str, limit: int):
        self.base = f"/v1/queues/{event}/entries"
        self.host, _, self.port = GATEWAY.removeprefix("http://").partition(":")
        # Las peticiones de una cuenta alternan entre instancias del gateway, como hace Traefik:
        # el límite por cuenta es de cada instancia (IMP-26).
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

    async def join(self, user: str, name: str = "unirse") -> Reply:
        return await self.call(name, "POST", user)

    async def read(self, user: str, entry: str, name: str = "consultar") -> dict:
        r = await self.call(name, "GET", user, f"/{entry}")
        if r.status != 200:
            raise SystemExit(f"FALLO: GET respondió {r.status}: {r.body!r}")
        return r.json()


class Admissions:
    """Mensajes admission.* del evento, en una cola temporal propia."""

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
        """Máximo de pases activos simultáneos; a igual instante, primero el fin del anterior."""
        steps = sorted([(ms(e["occurred_at"]), 1) for e in self.granted.values()]
                       + [(ms(e["occurred_at"]), -1) for e in self.ended.values()])
        active = peak = 0
        for _, delta in steps:
            active += delta
            peak = max(peak, active)
        return peak

    def peak_rate(self) -> int:
        """Máximo de admitidos en cualquier ventana de 1 s."""
        times = sorted(ms(e["occurred_at"]) for e in self.granted.values())
        return max(sum(t <= x < t + 1000 for x in times) for t in times)


async def eventually(condition, timeout: float, text: str) -> None:
    deadline = time.monotonic() + timeout
    while not await condition():
        if time.monotonic() > deadline:
            raise SystemExit(f"FALLO: tiempo agotado: {text}")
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
    r = await c.join(extra, "otros")
    check(r.status == 404, "evento sin publicar: 404 event_not_found")
    await publish([message("event.published", catalog.PRODUCER, data)])

    async def opened() -> bool:
        return (await c.join(users[0], "otros")).status in (200, 202)

    await eventually(opened, 15, "la fila no abrió")

    # 1. Nadie tiene dos entradas: cada usuario entra desde dos dispositivos a la vez.
    twice = [u for u in users for _ in range(2)]
    random.shuffle(twice)
    start = time.perf_counter()
    answers = list(zip(twice, await asyncio.gather(*(c.join(u) for u in twice)), strict=True))
    seconds = time.perf_counter() - start
    codes = [r.status for _, r in answers]
    created = codes.count(202)
    check(set(codes) == {200, 202} and created == USERS - 1,
          f"{len(twice)} altas simultáneas de {USERS} usuarios: una entrada por usuario "
          f"({len(twice) / seconds:.0f}/s)")
    entries: dict[str, set] = {}
    for u, r in answers:
        entries.setdefault(u, set()).add(r.json()["entry_id"])
    check(all(len(ids) == 1 for ids in entries.values())
          and len({next(iter(i)) for i in entries.values()}) == USERS,
          "sin entradas duplicadas ni compartidas")
    ids = {u: next(iter(i)) for u, i in entries.items()}

    # 2. El usuario 3 001 recibe queue_full.
    r = await c.join(extra, "fila llena")
    check(r.status == 503 and r.json()["code"] == "queue_full"
          and int(r.headers["retry-after"]) > 0,
          f"usuario {USERS + 1}: 503 queue_full con Retry-After {r.headers.get("retry-after")}")
    full = await asyncio.gather(*(
        c.join(stable_id(f"tarde-{i}"), "fila llena") for i in range(200)))
    check(all(r.json()["code"] == "queue_full" for r in full), "200 usuarios más: queue_full")

    # 3. La posición se conserva al refrescar (GET y POST repetido).
    first = dict(zip(users, await asyncio.gather(*(c.read(u, ids[u]) for u in users)),
                     strict=True))
    check(sorted(b["position"] for b in first.values()) == list(range(1, USERS + 1)),
          f"posiciones 1..{USERS} sin huecos ni repetidas")
    again = await asyncio.gather(*(c.join(u, "refrescar") for u in users))
    check(all(r.status == 200 and r.json() == first[u]
              for u, r in zip(users, again, strict=True)),
          "al refrescar: misma entrada y misma posición para todos")

    # 4. Admisión: todos consultan según poll_after hasta que se llena el tope.
    await status("ON_SALE")
    expected = min(cap, USERS)
    last, stop, backwards, polls = dict(first), asyncio.Event(), [], 0

    async def follow(user: str) -> None:
        nonlocal polls
        await asyncio.sleep(random.random() * last[user]["poll_after"])
        while not stop.is_set():
            body = await c.read(user, ids[user], "sondeo")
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
    await asyncio.sleep(12)  # con el tope lleno no debe entrar nadie más
    polled = time.perf_counter() - start
    stop.set()
    await asyncio.gather(*followers)
    check(len(watch.granted) == expected,
          f"{expected} admitidos en {filled_in:.1f} s y ninguno más en 12 s: tope {cap}")
    check(watch.peak_rate() <= rate,
          f"máximo {watch.peak_rate()} admitidos en cualquier segundo: tasa {rate}/s")
    check(not backwards, f"nadie retrocedió ({polls} sondeos, {polls / polled:.0f}/s)")
    admitted = {e["data"]["user_id"]: e["data"] for e in watch.granted.values()}
    check({first[u]["position"] for u in admitted} == set(range(1, expected + 1)),
          f"admitidos por orden de llegada: posiciones 1..{expected}")
    for u in users:
        last[u] = await c.read(u, ids[u], "otros") if u in admitted else last[u]
    check(all(last[u]["status"] == "ADMITTED" and last[u]["admission_pass"] == d["pass_id"]
              for u, d in admitted.items())
          and len({d["pass_id"] for d in admitted.values()}) == expected,
          "pase único por admitido, igual al de admission.granted")
    r = await c.join(extra, "fila llena")
    check(r.json().get("code") == "queue_full",
          f"usuario {USERS + 1} sigue recibiendo queue_full (los admitidos cuentan)")

    # 5. hold.closed: un pase no vigente no hace nada (D6); PAID libera el hueco.
    sample = list(admitted.items())[:20]

    def closed(user: str, pass_id: str):
        return message("hold.closed", PRODUCER, {
            "hold_id": str(uuid.uuid4()), "event_id": event, "user_id": user,
            "pass_id": pass_id, "reason": "PAID", "counts_as_attempt": False, "attempts": 0})

    await publish([closed(u, "pase-que-no-es-vigente") for u, _ in sample])
    await asyncio.sleep(3)
    check(not watch.ended and len(watch.granted) == expected,
          "D6: 20 hold.closed con otro pass_id no tienen efecto")
    await publish([closed(u, d["pass_id"]) for u, d in sample])

    async def replaced() -> bool:
        return len(watch.ended) >= 20 and len(watch.granted) >= expected + 20

    await eventually(replaced, 15, "reemplazo de 20 pases")
    await asyncio.sleep(2)
    check(len(watch.ended) == 20 and len(watch.granted) == expected + 20
          and {e["data"]["reason"] for e in watch.ended.values()} == {"PAID"},
          "20 PAID liberan 20 huecos y entran los 20 siguientes")
    check(watch.peak_active() <= cap and watch.peak_rate() <= rate,
          f"pases activos: máximo {watch.peak_active()}, tope {cap}")
    r = await c.join(extra, "otros")
    check(r.status == 202, f"con lugares libres, el usuario {USERS + 1} entra")

    # 6. Cancelación.
    await status("CANCELLED")

    async def all_ended() -> bool:
        return len(watch.ended) >= len(watch.granted)

    await eventually(all_ended, 30, "fin de todos los pases")

    async def drained() -> bool:
        return (await c.read(users[0], ids[users[0]], "otros"))["status"] in ("DONE", "LEFT")

    await eventually(drained, 15, "cierre de la fila")
    check({e["data"]["reason"] for e in watch.ended.values()} == {"PAID", "EVENT_CANCELLED"},
          f"CANCELLED termina los pases ({len(watch.ended)} en total)")
    await watch.connection.close()

    print("\nLatencia p95 (ms) y muestras:")
    for key in ("unirse", "consultar", "refrescar", "sondeo", "fila llena"):
        print(f"  {key:<11} {p95(key):7.1f}  ({len(samples[key])})")
    check(p95("sondeo") <= 200 and p95("fila llena") <= 200,
          "M14/M15: p95 de sondeo y de fila llena ≤ 200 ms")
    print("H1 verificado")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="verify_h1")
    parser.add_argument("--rate", type=int, default=int(os.environ.get("ADMISSION_RATE_PER_SEC", 50)))
    parser.add_argument("--cap", type=int,
                        default=int(os.environ.get("ADMISSION_CAP_ACTIVE_PASSES", 1000)))
    parser.add_argument("--concurrency", type=int, default=50)
    args = parser.parse_args()
    asyncio.run(verify(args.rate, args.cap, args.concurrency))
