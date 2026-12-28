"""Hito H2 contra el stack desplegado, por HTTP (api-gateway) y RabbitMQ. No lee ninguna base.

Lo lanza scripts/verify_h2.sh, que reduce los tiempos por configuración. Necesita el seed (amigos).
"""
import argparse
import asyncio
import json
import os
import random
import socket
import time
import urllib.request
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta

import aio_pika

import catalog
from stubkit import iso, message, publish, stable_id
from verify_h1 import Client, check, eventually, ms, p95, samples

KEYS = ("admission.granted", "hold.created", "hold.closed", "availability.changed")
M8_SEC = 15
N = 200
# Primer grupo de cada escenario: ninguna cuenta participa en dos (límite por cuenta, IMP-26).
OVERLAP, RETRIES, LATE, INACTIVE, ATTEMPTS = N, 2 * N, 500, 510, 520
PROBE_SEC = 1  # ritmo del límite de POST /v1/holds


def person(group: int, member: int = 0) -> str:
    """Usuario del seed; los 6 de cada grupo son amigos entre sí."""
    return stable_id(f"user-{group * 6 + member + 1:04}")


def group_of(group: int) -> list[str]:
    return [person(group, m) for m in range(6)]


class Watch:
    """Todos los mensajes de los eventos de la prueba, en una cola temporal propia."""

    def __init__(self):
        self.seen: dict[str, dict] = {}

    async def start(self) -> None:
        self.connection = await aio_pika.connect(os.environ["RABBITMQ_URL"])
        channel = await self.connection.channel()
        queue = await channel.declare_queue(exclusive=True, auto_delete=True)
        for key in KEYS:
            await queue.bind("ticketguard.events", key)
        await queue.consume(self.on_message, no_ack=True)

    async def on_message(self, msg) -> None:
        envelope = json.loads(msg.body)
        self.seen[envelope["event_id"]] = envelope

    def of(self, kind: str, event: str) -> list[dict]:
        return [e for e in self.seen.values()
                if e["type"] == kind and e["data"]["event_id"] == event]


class Event:
    def __init__(self, label: str, concurrency: int):
        self.data = catalog.published(f"h2-{uuid.uuid4().hex[:8]}-{label}", "C", datetime.now(UTC))
        self.id = self.data["event_id"]
        self.http = Client(self.id, concurrency)
        self.entries: dict[str, dict] = {}

    async def status(self, value: str) -> None:
        await publish([message("event.status_changed", catalog.PRODUCER, {
            "event_id": self.id, "status": value, "sale_opens_at": iso(datetime.now(UTC))})])

    async def open(self) -> None:
        await publish([message("event.published", catalog.PRODUCER, self.data)])
        await self.status("ON_SALE")

    async def join(self, user: str) -> dict:
        r = await self.http.join(user)
        if r.status not in (200, 202):
            raise SystemExit(f"FALLO: unirse respondió {r.status}: {r.body!r}")
        self.entries[user] = r.json()
        return self.entries[user]

    async def entry(self, user: str) -> dict:
        return await self.http.read(user, self.entries[user]["entry_id"])

    async def admit(self, users: list[str]) -> None:
        """Todos admitidos y con el pase ya recibido por reservation (sonda sin asientos)."""
        async def known() -> bool:
            return (await self.http.join(users[0])).status in (200, 202)

        await eventually(known, 15, "evento publicado")
        await asyncio.gather(*(self.join(u) for u in users))

        async def one(user: str) -> None:
            deadline = time.monotonic() + 30
            while self.entries[user]["status"] != "ADMITTED":
                await asyncio.sleep(0.3)
                self.entries[user] = await self.entry(user)
                if time.monotonic() > deadline:
                    raise SystemExit("FALLO: tiempo agotado esperando admisión")
            while True:
                r = await self.hold(user, [], [], name="sonda")
                code = r.json()["code"]
                if code == "seats_not_contiguous":
                    return
                if code not in ("admission_not_ready", "sale_not_open") \
                        or time.monotonic() > deadline:
                    raise SystemExit(f"FALLO: la sonda respondió {r.status} {code}")
                await asyncio.sleep(PROBE_SEC)

        await asyncio.gather(*(one(u) for u in users))

    async def hold(self, user, seats, people=None, key=None, pass_id=None, name="retener"):
        body = {"event_id": self.id, "seats": [
            {"seat_id": s, "beneficiary_id": p}
            for s, p in zip(seats, people if people is not None else [user], strict=True)]}
        return await self.http.send(
            name, "POST", "/v1/holds", user, json.dumps(body).encode(),
            {"X-Event-ID": self.id, "Idempotency-Key": key or str(uuid.uuid4()),
             "X-Admission-Pass": pass_id or self.entries[user].get("admission_pass", "x" * 22),
             "Content-Type": "application/json"})

    async def cancel(self, user, hold_id):
        return await self.http.send("cancelar", "DELETE", f"/v1/holds/{hold_id}", user,
                                    headers={"X-Event-ID": self.id})

    async def active(self, user) -> list:
        r = await self.http.send("listar", "GET", f"/v1/holds?event_id={self.id}&status=active",
                                 user, headers={"X-Event-ID": self.id})
        return r.json()["items"]


def outcome(replies) -> dict:
    return dict(Counter(r.status if r.status < 400 else r.json()["code"] for r in replies))


def row(number: int, count: int = 25) -> list[str]:
    return [f"Z1-R{number:02}-S{s:02}" for s in range(1, count + 1)]


async def contention() -> Event:
    e = Event("bloque", N)
    await e.open()
    buyers = [person(g) for g in range(N)]
    await e.admit(buyers)
    block = row(1)[:6]
    start = time.perf_counter()
    got = await asyncio.gather(*(e.hold(u, block, group_of(g)) for g, u in enumerate(buyers)))
    seconds = time.perf_counter() - start
    check(outcome(got) == {201: 1, "seats_unavailable": N - 1},
          f"M5/M6: {N} simultáneas por el mismo bloque de 6 en {seconds:.2f} s: {outcome(got)}")
    e.winner = next(u for u, r in zip(buyers, got, strict=True) if r.status == 201)
    e.hold_body = next(r.json() for r in got if r.status == 201)
    check((await e.active(e.winner)) == [e.hold_body],
          "S3: GET /v1/holds?status=active recupera la retención del ganador")
    return e


async def overlap() -> Event:
    e = Event("diez", N)
    zone = e.data["zones"][0]
    zone["rows"] = [{"row_id": "Z1-R01", "seats": zone["rows"][0]["seats"][:10]}]
    await e.open()
    buyers = [person(OVERLAP + g) for g in range(N)]
    await e.admit(buyers)
    rng = random.Random(2)

    async def attempt(g: int):
        n = rng.randint(1, 6)
        first = rng.randint(0, 10 - n)
        return await e.hold(buyers[g], row(1)[first:first + n], group_of(OVERLAP + g)[:n])

    got = await asyncio.gather(*(attempt(g) for g in range(N)))
    taken = [s["seat_id"] for r in got if r.status == 201 for s in r.json()["seats"]]
    check(set(outcome(got)) <= {201, "seats_unavailable"} and taken
          and len(taken) == len(set(taken)) <= 10,
          f"M5/M6: {N} aleatorias sobre 10 asientos libres: {outcome(got)}, "
          f"{len(taken)} asientos sin solaparse")
    return e


async def retries(watch: Watch) -> Event:
    e = Event("claves", N)
    await e.open()
    users = [person(RETRIES + g) for g in range(40)]
    await e.admit(users)
    keys = {u: str(uuid.uuid4()) for u in users}
    calls = [(i, u) for i, u in enumerate(users) for _ in range(5)]
    random.shuffle(calls)
    got = await asyncio.gather(*(
        e.hold(u, [row(1 + i // 20)[i % 20]], key=keys[u]) for i, u in calls))
    ids: dict[str, set] = {}
    for (_, u), r in zip(calls, got, strict=True):
        ids.setdefault(u, set()).add(r.json().get("id"))
    fresh = [r for r in got if r.headers.get("idempotent-replayed") != "true"]
    check(outcome(got) == {201: 200} and len(fresh) == 40
          and all(len(x) == 1 for x in ids.values()),
          f"200 peticiones (40 claves × 5 a la vez): 40 reservas, 160 con Idempotent-Replayed: {outcome(got)}")
    r = await e.hold(users[0], [row(1)[0]], key=keys[users[0]], pass_id="y" * 22)
    check(r.status == 201 and r.headers.get("idempotent-replayed") == "true",
          "la clave se comprueba antes que el pase")
    r = await e.hold(users[1], [row(9)[0]], key=keys[users[1]])
    check(r.status == 422 and r.json()["code"] == "idempotency_key_reuse",
          "misma clave y otro cuerpo: 422 idempotency_key_reuse")
    r = await e.hold(users[2], [row(9)[0]])
    check(r.status == 200 and r.json()["id"] in ids[users[2]],
          "otra clave: 200 con la reserva existente (I3)")

    async def published() -> bool:
        return len(watch.of("hold.created", e.id)) >= 40

    await eventually(published, 10, "hold.created")
    check(len(watch.of("hold.created", e.id)) == 40
          and {m["data"]["pass_id"] for m in watch.of("hold.created", e.id)}
          == {e.entries[u]["admission_pass"] for u in users},
          "un hold.created por reserva, con el pass_id vigente (D6)")
    return e


async def expiry(e: Event, watch: Watch) -> None:
    """Otro usuario intenta el bloque del ganador hasta conseguirlo."""
    expires = ms(e.hold_body["expires_at"]) / 1000
    late = person(LATE)
    await asyncio.sleep(max(0.0, expires - time.time() - 5))
    await e.admit([late])
    block = [s["seat_id"] for s in e.hold_body["seats"]]
    people = group_of(LATE)
    early = await e.hold(late, block, people)
    check(time.time() < expires and early.status == 409, "antes de expirar el bloque sigue tomado")
    while True:
        r = await e.hold(late, block, people)
        if r.status == 201:
            break
        if r.status != 409:
            raise SystemExit(f"FALLO: el intento respondió {r.status} {r.body!r}")
        if time.time() > expires + M8_SEC:
            raise SystemExit(f"FALLO: M8, sigue en {r.status} {M8_SEC} s después de expirar")
        await asyncio.sleep(PROBE_SEC)
    waited = time.time() - expires
    check(0 <= waited <= M8_SEC,
          f"M8: el bloque vuelve a estar disponible {waited:.1f} s después de expirar")


async def expirations(events: list[Event], watch: Watch) -> None:
    """Todas las retenciones de la prueba que vencen se liberan en ≤ 15 s y con un solo cierre."""
    for e in events:
        created = {m["data"]["hold_id"]: m["data"] for m in watch.of("hold.created", e.id)}
        mine = {h for h, d in created.items() if ms(d["expires_at"]) / 1000 < time.time()}

        async def done(e=e, mine=mine) -> bool:
            return mine <= {m["data"]["hold_id"] for m in watch.of("hold.closed", e.id)}

        await eventually(done, M8_SEC + 5, "cierres por expiración")
        closed = [m for m in watch.of("hold.closed", e.id) if m["data"]["hold_id"] in mine]
        delays = [(ms(m["occurred_at"]) - ms(created[m["data"]["hold_id"]]["expires_at"])) / 1000
                  for m in closed]
        check(len(closed) == len(mine) and max(delays) <= M8_SEC
              and {m["data"]["reason"] for m in closed} == {"EXPIRED"}
              and all(m["data"]["pass_id"] == created[m["data"]["hold_id"]]["pass_id"]
                      for m in closed),
              f"M8: {len(closed)} retenciones vencidas, liberadas en {max(delays):.1f} s o menos")


async def availability(e: Event, watch: Watch) -> None:
    async def settled() -> bool:
        z1 = [m["data"] for m in watch.of("availability.changed", e.id)
              if m["data"]["zone_id"] == "Z1"]
        return bool(z1) and max(z1, key=lambda d: d["version"])["held"] == 0

    await eventually(settled, 10, "availability.changed con held = 0")
    z1 = [m["data"] for m in watch.of("availability.changed", e.id) if m["data"]["zone_id"] == "Z1"]
    versions = [d["version"] for d in z1]
    check(len(set(versions)) == len(versions)
          and all(d["available"] + d["held"] + d["sold"] == 10 for d in z1),
          f"availability.changed: {len(z1)} mensajes, versiones únicas, totales coherentes")


def late_total(event: str) -> float:
    # Cada instancia lleva su contador.
    hosts = {a[4][0] for a in socket.getaddrinfo("queue-service", 8000, socket.AF_INET)}
    text = "\n".join(urllib.request.urlopen(f"http://{h}:8000/metrics", timeout=5).read().decode()
                     for h in hosts)
    return sum(float(line.rsplit(" ", 1)[1]) for line in text.splitlines()
               if line.startswith("late_hold_created_total{") and event in line)


async def inactivity(watch: Watch, limit: float, grace: float) -> Event:
    e = Event("inactividad", 20)
    await e.open()
    active, idle = person(INACTIVE), person(INACTIVE + 1)
    await e.admit([active, idle])
    before = await e.entry(active)
    r = await e.hold(active, [row(1)[0]])
    check(r.status == 201 and "inactive_expires_at" in before, "ambos admitidos; uno retiene")

    async def stopped() -> bool:
        return "inactive_expires_at" not in await e.entry(active)

    await eventually(stopped, 5, "hold.created no detuvo el temporizador")
    check("inactive_expires_at" in await e.entry(idle),
          "hold.created detiene el temporizador solo de quien retuvo")
    deadline = ms(e.entries[idle]["inactive_expires_at"]) / 1000
    await asyncio.sleep(max(0.0, deadline - time.time() + 0.5))
    r = await e.hold(idle, [row(2)[0]])
    check(r.status == 403 and r.json()["code"] == "admission_expired",
          "pasada la fecha límite, antes del margen: 403 admission_expired (D4b)")

    async def expired() -> bool:
        return (await e.entry(idle))["status"] == "EXPIRED"

    await eventually(expired, grace + 10, "vencimiento del inactivo")
    entry = await e.entry(active)
    check(entry["status"] == "ADMITTED" and time.time() > deadline + grace,
          "el inactivo vence (EXPIRED) y quien retuvo sigue ADMITTED")

    async def ended() -> bool:
        r = await e.hold(idle, [row(2)[0]])
        if r.status != 403:
            raise SystemExit(f"FALLO: pase vencido: {r.status} {r.body!r}")
        await asyncio.sleep(0 if r.json()["code"] == "invalid_admission_pass" else PROBE_SEC)
        return r.json()["code"] == "invalid_admission_pass"

    await eventually(ended, 10, "admission.ended en reservation")
    print("OK  después de admission.ended: 403 invalid_admission_pass", flush=True)

    # LIM-1: un hold.created que llega cuando el pase ya venció.
    now = datetime.now(UTC)
    late = message("hold.created", "reservation-service", {
        "hold_id": str(uuid.uuid4()), "event_id": e.id, "user_id": idle,
        "pass_id": e.entries[idle]["admission_pass"], "created_at": iso(now),
        "expires_at": iso(now + timedelta(seconds=30))})
    await publish([late])

    async def counted() -> bool:
        return late_total(e.id) == 1

    await eventually(counted, 5, "late_hold_created_total")
    watch.seen.pop(str(late.event_id), None)  # no es una retención real
    check((await e.entry(idle))["status"] == "EXPIRED",
          "LIM-1: hold.created tardío no revive el pase y suma late_hold_created_total")
    return e


async def three_attempts(watch: Watch) -> None:
    e = Event("intentos", 20)
    await e.open()
    user = person(ATTEMPTS)
    await e.admit([user])
    old = e.entries[user]
    for n in (1, 2, 3):
        r = await e.hold(user, [row(1)[0]])
        check(r.status == 201 and r.json()["attempts_left"] == 4 - n,
              f"intento {n}: retención creada, quedan {4 - n}")
        r = await e.cancel(user, r.json()["id"])
        check(r.status == 204, f"intento {n}: cancelada")
        if n < 3:
            check((await e.entry(user))["status"] == "ADMITTED", "el pase sigue vigente")
    r = await e.hold(user, [row(1)[0]])
    check(r.status == 403 and r.json()["code"] == "attempts_exhausted",
          "cuarta retención, en el acto: 403 attempts_exhausted (D4a)")

    async def done() -> bool:
        return (await e.entry(user))["status"] == "DONE"

    await eventually(done, 10, "fin del pase en queue")
    check((await e.entry(user))["ended_reason"] == "ATTEMPTS_EXHAUSTED",
          "queue termina el pase: DONE (ATTEMPTS_EXHAUSTED)")
    closed = sorted((m["data"]["attempts"], m["data"]["counts_as_attempt"], m["data"]["pass_id"])
                    for m in watch.of("hold.closed", e.id))
    check(closed == [(n, True, old["admission_pass"]) for n in (1, 2, 3)],
          "hold.closed con attempts 1, 2, 3 y el pass_id del pase (D6)")
    await asyncio.sleep(1)
    check((await e.hold(user, [row(1)[0]])).json()["code"] == "attempts_exhausted",
          "tras admission.ended sigue siendo attempts_exhausted (IMP-6)")

    await e.status("PAUSED")
    await asyncio.sleep(2)
    others = [person(ATTEMPTS + g) for g in range(1, 6)]
    for u in others:
        await e.join(u)
    again = await e.join(user)
    check(again["status"] == "WAITING" and again["position"] == 6
          and again["entry_id"] != old["entry_id"],
          "vuelve a unirse: entrada nueva al final de la fila (posición 6, detrás de 5)")
    await e.status("ON_SALE")
    await e.admit([*others, user])
    order = [m["data"]["user_id"] for m in sorted(
        watch.of("admission.granted", e.id), key=lambda m: ms(m["occurred_at"]))]
    r = await e.hold(user, [row(1)[0]])
    check(e.entries[user]["admission_pass"] != old["admission_pass"] and len(order) == 7
          and r.status == 201 and r.json()["attempts_left"] == 3,
          "admitido de nuevo: pase nuevo con 3 intentos (attempts por event, user, pass)")

    # En el acto: más tarde la retención ya habría expirado.
    await e.status("CANCELLED")

    def by_cancel() -> list[dict]:
        return [m["data"] for m in watch.of("hold.closed", e.id)
                if m["data"]["reason"] == "EVENT_CANCELLED"]

    async def cancelled() -> bool:
        return bool(by_cancel())

    await eventually(cancelled, 10, "cierre por evento cancelado")
    check([d["hold_id"] for d in by_cancel()] == [r.json()["id"]]
          and not by_cancel()[0]["counts_as_attempt"],
          "CANCELLED libera la retención activa sin contar intento")


async def verify(hold: float, limit: float, grace: float) -> None:
    watch = Watch()
    await watch.start()
    print(f"Configuración: retención {hold:g} s, inactividad {limit:g} s + {grace:g} s\n")
    await asyncio.sleep(grace + 1)  # el worker de admisión acaba de arrancar (IMP-11)
    a = await contention()
    (b, c), _, d, _ = await asyncio.gather(
        asyncio.gather(overlap(), retries(watch)), expiry(a, watch),
        inactivity(watch, limit, grace), three_attempts(watch))
    last = max(ms(m["data"]["expires_at"]) / 1000
               for e in (b, c, d) for m in watch.of("hold.created", e.id))
    await asyncio.sleep(max(0.0, last - time.time()) + 0.5)
    await expirations([a, b, c, d], watch)
    await availability(b, watch)

    for e in (a, b, c, d):
        await e.status("CANCELLED")
    await watch.connection.close()
    print(f"\nPOST /v1/holds p95 {p95('retener'):.0f} ms ({len(samples['retener'])} peticiones, "
          f"409 incluidos; con {N} conexiones a la vez)")
    print("H2 verificado")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="verify_h2")
    parser.add_argument("--hold", type=float, required=True)
    parser.add_argument("--inactivity", type=float, required=True)
    parser.add_argument("--grace", type=float, required=True)
    args = parser.parse_args()
    asyncio.run(verify(args.hold, args.inactivity, args.grace))
