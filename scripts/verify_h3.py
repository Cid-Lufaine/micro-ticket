"""Hito H3 contra el stack desplegado, por HTTP (api-gateway) y RabbitMQ. No lee ninguna base.

Lo lanza scripts/verify_h3.sh, que detiene y arranca payment-service entre las fases. Necesita el seed.
  main     S1, S5 y S2 (psp-sim lento), con los 120 s reales
  down     payment-service detenido: orden incierta, breaker abierto
  recover  payment-service arrancado: reconciliación y cierre del breaker
"""
import argparse
import asyncio
import json
import time
import urllib.request
import uuid

import verify_h2
from stubkit import OUT
from verify_h1 import check, eventually, ms, p95
from verify_h2 import Event, Watch, group_of, person, row

verify_h2.KEYS = (*verify_h2.KEYS, "payment.completed", "ticket.issued", "admission.ended")
STATE = OUT / "verify-h3.json"
M12_SEC = 120
M3_SEC = 4


async def faults(**values) -> None:
    def send() -> None:
        urllib.request.urlopen(urllib.request.Request(
            "http://psp-sim:8000/psp/admin/faults", json.dumps(values).encode(),
            {"Content-Type": "application/json"}), timeout=5).read()

    await asyncio.to_thread(send)


async def approve(rate: float) -> None:
    """Fallos normales con una tasa de aprobación fija: cada escenario decide su resultado."""
    await faults(mode="normal", approval_rate=rate)


class Sale(Event):
    async def pay(self, user, hold, key=None, name="pagar"):
        return await self.http.send(
            name, "POST", f"/v1/holds/{hold}/checkout", user,
            json.dumps({"payment_method": {"type": "simulated_card", "token": "tok_ok"}}).encode(),
            {"X-Event-ID": self.id, "Idempotency-Key": key or str(uuid.uuid4()),
             "Content-Type": "application/json"})

    async def get(self, user, path):
        return await self.http.send("consultar", "GET", path, user,
                                    headers={"X-Event-ID": self.id})

    async def order(self, user, order) -> dict:
        r = await self.get(user, f"/v1/orders/{order}")
        check_quiet(r.status == 200, f"orden: {r.status} {r.body!r}")
        return r.json()

    async def held(self, user, seats, people=None) -> str:
        r = await self.hold(user, seats, people)
        check_quiet(r.status == 201, f"retención: {r.status} {r.body!r}")
        return r.json()["id"]

    async def follow(self, user, order, limit) -> tuple[dict, float]:
        """Consulta hasta un estado final; comprueba que nunca hay tickets antes de PAID."""
        start = time.monotonic()
        while True:
            body = await self.order(user, order)
            check_quiet("ticket_ids" not in body or body["status"] == "PAID",
                        "tickets antes de PAID")
            if body["status"] not in ("PENDING_PAYMENT", "PAYMENT_UNCERTAIN"):
                return body, time.monotonic() - start
            check_quiet(body["retry_after"] == 5, "retry_after")
            if time.monotonic() - start > limit:
                raise SystemExit(f"FALLO: la orden sigue en {body['status']} tras {limit} s")
            await asyncio.sleep(0.5)


def check_quiet(ok: bool, text: str) -> None:
    if not ok:
        raise SystemExit(f"FALLO: {text}")


def closed_of(watch, event, hold) -> list[dict]:
    return [m["data"] for m in watch.of("hold.closed", event.id) if m["data"]["hold_id"] == hold]


async def s1(e: Sale, watch: Watch) -> None:
    await approve(1)
    user, people = person(0), group_of(0)
    hold = await e.held(user, row(1)[:6], people)
    key = str(uuid.uuid4())
    r = await e.pay(user, hold, key)
    check(r.status == 200 and r.json()["status"] == "PAID", "S1: checkout 200 PAID")
    order = r.json()["order_id"]
    body = await e.order(user, order)
    check(body["status"] == "PAID" and len(body["ticket_ids"]) == 6,
          "S1: GET /v1/orders/{id} PAID con 6 tickets")
    tickets = {}
    for seat, p in zip(row(1)[:6], people, strict=True):
        r = await e.get(p, "/v1/tickets?role=holder&limit=100")
        mine = [t for t in r.json()["items"] if t["event_id"] == e.id]
        check_quiet([(t["seat_id"], t["holder_id"], t["payer_id"]) for t in mine]
                    == [(seat, p, user)], f"ticket de {p}: {mine}")
        tickets[p] = mine[0]["id"]
    seen = [(await e.get(who, f"/v1/tickets/{tickets[people[1]]}")).status
            for who in (user, people[1], people[2])]
    check(sorted(tickets.values()) == sorted(body["ticket_ids"]) and seen == [200, 200, 404]
          and (await e.get(person(50), f"/v1/orders/{order}")).status == 404,
          "S1: un ticket nominativo por beneficiario, visible para su titular y quien pagó; "
          "ajeno, 404")
    again = await e.pay(user, hold, key)
    check(again.status == 200 and again.headers.get("idempotent-replayed") == "true",
          "S1: misma clave, respuesta original con Idempotent-Replayed")

    async def messages() -> bool:
        return (len(watch.of("ticket.issued", e.id)) == 6 and bool(closed_of(watch, e, hold))
                and any(m["data"]["order_id"] == order and m["data"]["status"] == "SUCCEEDED"
                        for m in watch.seen.values() if m["type"] == "payment.completed"))

    await eventually(messages, 10, "mensajes de la confirmación")
    await asyncio.sleep(2)  # payment.completed ya llegó a reservation: segundo disparador
    check(len(watch.of("ticket.issued", e.id)) == 6
          and [d["reason"] for d in closed_of(watch, e, hold)] == ["PAID"],
          "I4: respuesta síncrona y payment.completed; un solo hold.closed (PAID) y 6 ticket.issued")

    async def done() -> bool:
        entry = await e.entry(user)
        return entry["status"] == "DONE" and entry["ended_reason"] == "PAID"

    await eventually(done, 10, "fin del pase")
    print("OK  S1: queue termina el pase: DONE (PAID)", flush=True)

    async def sold() -> bool:
        z = [m["data"] for m in watch.of("availability.changed", e.id)
             if m["data"]["zone_id"] == "Z1"]
        return bool(z) and max(z, key=lambda d: d["version"])["sold"] == 6

    await eventually(sold, 10, "availability.changed con sold = 6")
    print("OK  S1: availability.changed con sold = 6", flush=True)


async def s5(e: Sale, watch: Watch) -> None:
    await approve(0)
    user = person(1)
    old = e.entries[user]
    for n in (1, 2, 3):
        hold = await e.held(user, row(2)[:1])
        r = await e.pay(user, hold)
        body = r.json()
        check(r.status == 402 and body["code"] == "payment_declined"
              and body["attempts_left"] == 3 - n, f"S5: rechazo {n}: 402, quedan {3 - n}")
        held = (await e.get(user, f"/v1/holds/{hold}")).json()
        order = await e.order(user, held["order_id"])
        check_quiet(held["status"] == "PAYMENT_DECLINED" and order["status"] == "PAYMENT_FAILED",
                    f"estados tras el rechazo: {held['status']} {order['status']}")
    r = await e.hold(user, row(2)[:1])
    check(r.status == 403 and r.json()["code"] == "attempts_exhausted",
          "S5: cuarta retención: 403 attempts_exhausted")

    async def done() -> bool:
        entry = await e.entry(user)
        return entry["status"] == "DONE" and entry["ended_reason"] == "ATTEMPTS_EXHAUSTED"

    await eventually(done, 10, "fin del pase por intentos")
    mine = [m["data"] for m in watch.of("hold.closed", e.id) if m["data"]["user_id"] == user]
    check([(d["reason"], d["counts_as_attempt"], d["attempts"]) for d in
           sorted(mine, key=lambda d: d["attempts"])]
          == [("PAYMENT_DECLINED", True, n) for n in (1, 2, 3)],
          "S5: hold.closed con attempts 1, 2, 3; queue termina el pase (ATTEMPTS_EXHAUSTED)")
    await e.status("PAUSED")
    await asyncio.sleep(2)
    others = [person(g) for g in range(60, 65)]
    for u in others:
        await e.join(u)
    again = await e.join(user)
    check(again["status"] == "WAITING" and again["position"] == 6
          and again["entry_id"] != old["entry_id"],
          "S5: al volver queda al final de la fila (posición 6, detrás de 5)")
    await e.status("ON_SALE")
    await e.admit([*others, user])
    await approve(1)
    hold = await e.held(user, row(2)[:1])
    r = await e.pay(user, hold)
    check(r.status == 200, "S5: con el pase nuevo retiene y paga los mismos asientos")


async def slow(e: Sale, watch: Watch, user: str, seat: str, delay: float) -> tuple[str, str, float]:
    """Checkout con psp-sim lento: 202 dentro del límite, asiento retenido y nunca éxito."""
    await faults(mode="slow", approval_rate=1, delay_min_ms=int(delay * 1000),
                 delay_max_ms=int(delay * 1000))
    hold = await e.held(user, [seat])
    start = time.monotonic()
    r = await e.pay(user, hold, name="pagar incierto")
    took = time.monotonic() - start
    body = r.json()
    check(r.status == 202 and body["status"] == "PAYMENT_UNCERTAIN"
          and body["retry_after"] == 5 and took < 5,
          f"S2: psp-sim tarda {delay:g} s: 202 PAYMENT_UNCERTAIN en {took:.1f} s")
    order = await e.order(user, body["order_id"])
    check_quiet(order["status"] == "PAYMENT_UNCERTAIN" and "ticket_ids" not in order,
                f"orden: {order}")
    return hold, body["order_id"], time.monotonic()


async def s2_success(e: Sale, watch: Watch, user, hold, order, seat) -> None:
    body, seconds = await e.follow(user, order, M12_SEC)
    check(body["status"] == "PAID" and len(body["ticket_ids"]) == 1,
          f"S2 6a: el éxito llega a tiempo: PAID en {seconds:.1f} s (límite {M12_SEC})")


async def s2_late(e: Sale, watch: Watch, user, hold, order, seat, since, delay) -> None:
    body, _ = await e.follow(user, order, M12_SEC + 5)
    seconds = time.monotonic() - since
    check(body["status"] == "EXPIRED_UNPAID" and seconds <= M12_SEC,
          f"S2 6c / M12: sin respuesta: EXPIRED_UNPAID a los {seconds:.1f} s (límite {M12_SEC})")
    r = await e.hold(user, [seat])
    check(r.status == 201 and r.json()["attempts_left"] == 3,
          "S2 6c: asiento libre al instante y sin contar intento (R10)")
    await e.cancel(user, r.json()["id"])

    def completed() -> list[dict]:
        return [m["data"] for m in watch.seen.values()
                if m["type"] == "payment.completed" and m["data"]["order_id"] == order]

    async def arrived() -> bool:
        return bool(completed())

    await eventually(arrived, delay - M12_SEC + 20, "éxito tardío")
    check([d["status"] for d in completed()] == ["SUCCEEDED"], "S2 7: el éxito tardío llega")

    async def refunded() -> bool:
        return await asyncio.to_thread(payment_status, order) == "REFUNDED"

    await eventually(refunded, 20, "reembolso")
    check(True, "S2 7: el éxito tardío se reembolsa (payment REFUNDED)")
    body = await e.order(user, order)
    check(body["status"] == "EXPIRED_UNPAID" and "ticket_ids" not in body
          and [d["reason"] for d in closed_of(watch, e, hold)] == ["PLATFORM_FAILURE"]
          and not any(m["data"]["seat_id"] == seat for m in watch.of("ticket.issued", e.id)),
          "I5: la reserva terminó una sola vez; no se emitió ningún ticket")


def payment_status(order: str) -> str | None:
    """payment-service por la red interna, con un token de servicio."""
    import os

    from ticketguard_common.auth import issue_service_token

    token = issue_service_token(os.environ["SERVICE_TOKEN_SECRET"], issuer="verify-h3",
                                audience="payment-service", scope="payments:write")
    request = urllib.request.Request(
        f"http://payment-service:8000/internal/v1/payments?idempotency_key={order}",
        headers={"Authorization": f"Bearer {token}"})
    return json.loads(urllib.request.urlopen(request, timeout=5).read())["status"]


async def main_phase() -> None:
    watch = Watch()
    await watch.start()
    e, late = Sale("venta", 50), Sale("lenta", 20)
    await e.open()
    await late.open()
    await e.admit([person(0), person(1)])
    a, b = person(10), person(11)
    await late.admit([a, b])
    delay = M12_SEC + 20
    # Retardo y resultado se fijan al llegar el cobro: los escenarios lentos siguen en segundo plano.
    h1, o1, _ = await slow(late, watch, a, row(1)[0], 8)
    h2, o2, since = await slow(late, watch, b, row(2)[0], delay)
    background = asyncio.gather(
        s2_success(late, watch, a, h1, o1, row(1)[0]),
        s2_late(late, watch, b, h2, o2, row(2)[0], since, delay))
    await s1(e, watch)
    await s5(e, watch)
    await background

    await approve(1)
    users = [person(g) for g in range(100, 140)]
    await e.admit(users)
    holds = await asyncio.gather(*(e.held(u, [row(5 + i // 25)[i % 25]])
                                   for i, u in enumerate(users)))
    got = await asyncio.gather(*(e.pay(u, h, name="pagar 40")
                                 for u, h in zip(users, holds, strict=True)))
    statuses = [r.status for r in got]
    check(statuses == [200] * 40 and p95("pagar 40") <= M3_SEC * 1000,
          f"M3: 40 checkouts a la vez, p95 {p95('pagar 40'):.0f} ms (límite {M3_SEC} s)")
    for x in (e, late):
        await x.status("CANCELLED")
    await watch.connection.close()


async def down_phase() -> None:
    e = Sale("caida", 40)
    await e.open()
    users = [person(g) for g in range(200, 230)]
    await e.admit(users)
    holds = await asyncio.gather(*(e.held(u, [row(1 + i // 25)[i % 25]])
                                   for i, u in enumerate(users)))
    pairs = list(zip(users, holds, strict=True))
    wave, kept = pairs[:16], pairs[16:]
    # A la vez: 8 por instancia. Todas salieron antes de que se abriera ningún breaker.
    got = await asyncio.gather(*(e.pay(*p, name="pagar caido") for p in wave))
    slowest = p95("pagar caido") / 1000
    check({(r.status, r.json()["status"]) for r in got} == {(202, "PAYMENT_UNCERTAIN")}
          and slowest < 5,
          f"E3a: payment-service detenido: 16 × 202 PAYMENT_UNCERTAIN, p95 {slowest:.1f} s (< 5)")
    uncertain = [(*p, r.json()["order_id"]) for p, r in zip(wave, got, strict=True)]
    refused = [await e.pay(*p, name="pagar 503") for p in kept]
    check(all(r.status == 503 and r.json()["code"] == "payment_unavailable"
              and int(r.headers["retry-after"]) > 0 for r in refused)
          and len({r.headers["x-served-by"] for r in refused}) == 2 and p95("pagar 503") < 500,
          f"breaker abierto en las dos instancias: {len(refused)} × 503 payment_unavailable, "
          f"p95 {p95('pagar 503'):.0f} ms")
    for u, hold in kept:
        state = (await e.get(u, f"/v1/holds/{hold}")).json()
        check_quiet(state["status"] == "ACTIVE" and "order_id" not in state, f"retención: {state}")
    print("OK  breaker abierto: las retenciones siguen ACTIVE y sin orden", flush=True)
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps({"id": e.id, "uncertain": uncertain, "kept": kept,
                                 "entries": e.entries, "at": time.time()}))


async def recover_phase() -> None:
    await approve(1)
    saved = json.loads(STATE.read_text())
    e = Sale("caida", 20)
    e.id, e.entries = saved["id"], saved["entries"]
    e.http.base = f"/v1/queues/{e.id}/entries"
    for u, hold, order in saved["uncertain"]:
        body, _ = await e.follow(u, order, M12_SEC)
        held = (await e.get(u, f"/v1/holds/{hold}")).json()
        check_quiet(body["status"] == "PAYMENT_FAILED" and held["attempts_left"] == 3,
                    f"{body} {held}")
    seconds = time.time() - saved["at"]
    check(True, f"S2 6b: {len(saved['uncertain'])} cobros inexistentes: PAYMENT_FAILED sin contar "
                f"intento, {seconds:.0f} s después")
    u, hold = saved["kept"][0]

    async def paid() -> bool:
        r = await e.pay(u, hold, name="pagar tras caida")
        check_quiet(r.status in (200, 503), f"{r.status} {r.body!r}")
        return r.status == 200

    await eventually(paid, 45, "el breaker no se cerró")
    check(True, "breaker: la sonda lo cierra y la retención conservada se paga (200 PAID)")
    await e.status("CANCELLED")


async def run(phase: str) -> None:
    try:
        await {"main": main_phase, "down": down_phase, "recover": recover_phase}[phase]()
    finally:
        await faults(mode="normal", approval_rate=0.7)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="verify_h3")
    parser.add_argument("phase", choices=["main", "down", "recover"])
    asyncio.run(run(parser.parse_args().phase))
