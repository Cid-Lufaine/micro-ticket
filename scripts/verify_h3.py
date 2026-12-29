"""Milestone H3 against the deployed stack, over HTTP (api-gateway) and RabbitMQ. It reads no database.

Started by scripts/verify_h3.sh, which stops and starts payment-service between the phases. Needs the seed.
  main     S1, S5 and S2 (slow psp-sim), with the real 120 s
  down     payment-service stopped: uncertain order, open breaker
  recover  payment-service started: reconciliation and closing of the breaker
"""
import argparse
import asyncio
import json
import time
import urllib.request
import uuid

import verify_h2
from stubkit import OUT
from verify_h1 import check, eventually, p95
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
    """Normal failures with a fixed approval rate: each scenario decides its result."""
    await faults(mode="normal", approval_rate=rate)


class Sale(Event):
    async def pay(self, user, hold, key=None, name="pay"):
        return await self.http.send(
            name, "POST", f"/v1/holds/{hold}/checkout", user,
            json.dumps({"payment_method": {"type": "simulated_card", "token": "tok_ok"}}).encode(),
            {"X-Event-ID": self.id, "Idempotency-Key": key or str(uuid.uuid4()),
             "Content-Type": "application/json"})

    async def get(self, user, path):
        return await self.http.send("read", "GET", path, user,
                                    headers={"X-Event-ID": self.id})

    async def order(self, user, order) -> dict:
        r = await self.get(user, f"/v1/orders/{order}")
        check_quiet(r.status == 200, f"order: {r.status} {r.body!r}")
        return r.json()

    async def held(self, user, seats, people=None) -> str:
        r = await self.hold(user, seats, people)
        check_quiet(r.status == 201, f"hold: {r.status} {r.body!r}")
        return r.json()["id"]

    async def follow(self, user, order, limit) -> tuple[dict, float]:
        """Polls until a final state; checks that there are never tickets before PAID."""
        start = time.monotonic()
        while True:
            body = await self.order(user, order)
            check_quiet("ticket_ids" not in body or body["status"] == "PAID",
                        "tickets before PAID")
            if body["status"] not in ("PENDING_PAYMENT", "PAYMENT_UNCERTAIN"):
                return body, time.monotonic() - start
            check_quiet(body["retry_after"] == 5, "retry_after")
            if time.monotonic() - start > limit:
                raise SystemExit(f"FAILED: the order is still {body['status']} after {limit} s")
            await asyncio.sleep(0.5)


def check_quiet(ok: bool, text: str) -> None:
    if not ok:
        raise SystemExit(f"FAILED: {text}")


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
          "S1: GET /v1/orders/{id} PAID with 6 tickets")
    tickets = {}
    for seat, p in zip(row(1)[:6], people, strict=True):
        r = await e.get(p, "/v1/tickets?role=holder&limit=100")
        mine = [t for t in r.json()["items"] if t["event_id"] == e.id]
        check_quiet([(t["seat_id"], t["holder_id"], t["payer_id"]) for t in mine]
                    == [(seat, p, user)], f"ticket of {p}: {mine}")
        tickets[p] = mine[0]["id"]
    seen = [(await e.get(who, f"/v1/tickets/{tickets[people[1]]}")).status
            for who in (user, people[1], people[2])]
    check(sorted(tickets.values()) == sorted(body["ticket_ids"]) and seen == [200, 200, 404]
          and (await e.get(person(50), f"/v1/orders/{order}")).status == 404,
          "S1: one named ticket per beneficiary, visible to its holder and to the payer; "
          "of another user, 404")
    again = await e.pay(user, hold, key)
    check(again.status == 200 and again.headers.get("idempotent-replayed") == "true",
          "S1: same key, original answer with Idempotent-Replayed")

    async def messages() -> bool:
        return (len(watch.of("ticket.issued", e.id)) == 6 and bool(closed_of(watch, e, hold))
                and any(m["data"]["order_id"] == order and m["data"]["status"] == "SUCCEEDED"
                        for m in watch.seen.values() if m["type"] == "payment.completed"))

    await eventually(messages, 10, "messages of the confirmation")
    await asyncio.sleep(2)  # payment.completed already reached reservation: second trigger
    check(len(watch.of("ticket.issued", e.id)) == 6
          and [d["reason"] for d in closed_of(watch, e, hold)] == ["PAID"],
          "I4: synchronous answer and payment.completed; a single hold.closed (PAID) and 6 ticket.issued")

    async def done() -> bool:
        entry = await e.entry(user)
        return entry["status"] == "DONE" and entry["ended_reason"] == "PAID"

    await eventually(done, 10, "end of the pass")
    print("OK  S1: queue ends the pass: DONE (PAID)", flush=True)

    async def sold() -> bool:
        z = [m["data"] for m in watch.of("availability.changed", e.id)
             if m["data"]["zone_id"] == "Z1"]
        return bool(z) and max(z, key=lambda d: d["version"])["sold"] == 6

    await eventually(sold, 10, "availability.changed with sold = 6")
    print("OK  S1: availability.changed with sold = 6", flush=True)


async def s5(e: Sale, watch: Watch) -> None:
    await approve(0)
    user = person(1)
    old = e.entries[user]
    for n in (1, 2, 3):
        hold = await e.held(user, row(2)[:1])
        r = await e.pay(user, hold)
        body = r.json()
        check(r.status == 402 and body["code"] == "payment_declined"
              and body["attempts_left"] == 3 - n, f"S5: decline {n}: 402, {3 - n} left")
        held = (await e.get(user, f"/v1/holds/{hold}")).json()
        order = await e.order(user, held["order_id"])
        check_quiet(held["status"] == "PAYMENT_DECLINED" and order["status"] == "PAYMENT_FAILED",
                    f"states after the decline: {held['status']} {order['status']}")
    r = await e.hold(user, row(2)[:1])
    check(r.status == 403 and r.json()["code"] == "attempts_exhausted",
          "S5: fourth hold: 403 attempts_exhausted")

    async def done() -> bool:
        entry = await e.entry(user)
        return entry["status"] == "DONE" and entry["ended_reason"] == "ATTEMPTS_EXHAUSTED"

    await eventually(done, 10, "end of the pass by attempts")
    mine = [m["data"] for m in watch.of("hold.closed", e.id) if m["data"]["user_id"] == user]
    check([(d["reason"], d["counts_as_attempt"], d["attempts"]) for d in
           sorted(mine, key=lambda d: d["attempts"])]
          == [("PAYMENT_DECLINED", True, n) for n in (1, 2, 3)],
          "S5: hold.closed with attempts 1, 2, 3; queue ends the pass (ATTEMPTS_EXHAUSTED)")
    await e.status("PAUSED")
    await asyncio.sleep(2)
    others = [person(g) for g in range(60, 65)]
    for u in others:
        await e.join(u)
    again = await e.join(user)
    check(again["status"] == "WAITING" and again["position"] == 6
          and again["entry_id"] != old["entry_id"],
          "S5: on return they are at the end of the queue (position 6, behind 5)")
    await e.status("ON_SALE")
    await e.admit([*others, user])
    await approve(1)
    hold = await e.held(user, row(2)[:1])
    r = await e.pay(user, hold)
    check(r.status == 200, "S5: with the new pass they hold and pay the same seats")


async def slow(e: Sale, watch: Watch, user: str, seat: str, delay: float) -> tuple[str, str, float]:
    """Checkout with a slow psp-sim: 202 within the limit, seat held and never a success."""
    await faults(mode="slow", approval_rate=1, delay_min_ms=int(delay * 1000),
                 delay_max_ms=int(delay * 1000))
    hold = await e.held(user, [seat])
    start = time.monotonic()
    r = await e.pay(user, hold, name="pay uncertain")
    took = time.monotonic() - start
    body = r.json()
    check(r.status == 202 and body["status"] == "PAYMENT_UNCERTAIN"
          and body["retry_after"] == 5 and took < 5,
          f"S2: psp-sim takes {delay:g} s: 202 PAYMENT_UNCERTAIN in {took:.1f} s")
    order = await e.order(user, body["order_id"])
    check_quiet(order["status"] == "PAYMENT_UNCERTAIN" and "ticket_ids" not in order,
                f"order: {order}")
    return hold, body["order_id"], time.monotonic()


async def s2_success(e: Sale, watch: Watch, user, hold, order, seat) -> None:
    body, seconds = await e.follow(user, order, M12_SEC)
    check(body["status"] == "PAID" and len(body["ticket_ids"]) == 1,
          f"S2 6a: the success arrives in time: PAID in {seconds:.1f} s (limit {M12_SEC})")


async def s2_late(e: Sale, watch: Watch, user, hold, order, seat, since, delay) -> None:
    body, _ = await e.follow(user, order, M12_SEC + 5)
    seconds = time.monotonic() - since
    check(body["status"] == "EXPIRED_UNPAID" and seconds <= M12_SEC,
          f"S2 6c / M12: no answer: EXPIRED_UNPAID after {seconds:.1f} s (limit {M12_SEC})")
    r = await e.hold(user, [seat])
    check(r.status == 201 and r.json()["attempts_left"] == 3,
          "S2 6c: seat free at once and without counting an attempt (R10)")
    await e.cancel(user, r.json()["id"])

    def completed() -> list[dict]:
        return [m["data"] for m in watch.seen.values()
                if m["type"] == "payment.completed" and m["data"]["order_id"] == order]

    async def arrived() -> bool:
        return bool(completed())

    await eventually(arrived, delay - M12_SEC + 20, "late success")
    check([d["status"] for d in completed()] == ["SUCCEEDED"], "S2 7: the late success arrives")

    async def refunded() -> bool:
        return await asyncio.to_thread(payment_status, order) == "REFUNDED"

    await eventually(refunded, 20, "refund")
    check(True, "S2 7: the late success is refunded (payment REFUNDED)")
    body = await e.order(user, order)
    check(body["status"] == "EXPIRED_UNPAID" and "ticket_ids" not in body
          and [d["reason"] for d in closed_of(watch, e, hold)] == ["PLATFORM_FAILURE"]
          and not any(m["data"]["seat_id"] == seat for m in watch.of("ticket.issued", e.id)),
          "I5: the reservation ended only once; no ticket was issued")


def payment_status(order: str) -> str | None:
    """payment-service through the internal network, with a service token."""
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
    e, late = Sale("sale", 50), Sale("slow", 20)
    await e.open()
    await late.open()
    await e.admit([person(0), person(1)])
    a, b = person(10), person(11)
    await late.admit([a, b])
    delay = M12_SEC + 20
    # Delay and result are fixed when the charge arrives: the slow scenarios go on in the background.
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
    got = await asyncio.gather(*(e.pay(u, h, name="pay 40")
                                 for u, h in zip(users, holds, strict=True)))
    statuses = [r.status for r in got]
    check(statuses == [200] * 40 and p95("pay 40") <= M3_SEC * 1000,
          f"M3: 40 checkouts at once, p95 {p95('pay 40'):.0f} ms (limit {M3_SEC} s)")
    for x in (e, late):
        await x.status("CANCELLED")
    await watch.connection.close()


async def down_phase() -> None:
    e = Sale("down", 40)
    await e.open()
    users = [person(g) for g in range(200, 230)]
    await e.admit(users)
    holds = await asyncio.gather(*(e.held(u, [row(1 + i // 25)[i % 25]])
                                   for i, u in enumerate(users)))
    pairs = list(zip(users, holds, strict=True))
    wave, kept = pairs[:16], pairs[16:]
    # At once: 8 per instance. All of them left before any breaker opened.
    got = await asyncio.gather(*(e.pay(*p, name="pay down") for p in wave))
    slowest = p95("pay down") / 1000
    check({(r.status, r.json()["status"]) for r in got} == {(202, "PAYMENT_UNCERTAIN")}
          and slowest < 5,
          f"E3a: payment-service stopped: 16 × 202 PAYMENT_UNCERTAIN, p95 {slowest:.1f} s (< 5)")
    uncertain = [(*p, r.json()["order_id"]) for p, r in zip(wave, got, strict=True)]
    refused = [await e.pay(*p, name="pay 503") for p in kept]
    check(all(r.status == 503 and r.json()["code"] == "payment_unavailable"
              and int(r.headers["retry-after"]) > 0 for r in refused)
          and len({r.headers["x-served-by"] for r in refused}) == 2 and p95("pay 503") < 500,
          f"breaker open in both instances: {len(refused)} × 503 payment_unavailable, "
          f"p95 {p95('pay 503'):.0f} ms")
    for u, hold in kept:
        state = (await e.get(u, f"/v1/holds/{hold}")).json()
        check_quiet(state["status"] == "ACTIVE" and "order_id" not in state, f"hold: {state}")
    print("OK  breaker open: the holds are still ACTIVE and without an order", flush=True)
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps({"id": e.id, "uncertain": uncertain, "kept": kept,
                                 "entries": e.entries, "at": time.time()}))


async def recover_phase() -> None:
    await approve(1)
    saved = json.loads(STATE.read_text())
    e = Sale("down", 20)
    e.id, e.entries = saved["id"], saved["entries"]
    e.http.base = f"/v1/queues/{e.id}/entries"
    for u, hold, order in saved["uncertain"]:
        body, _ = await e.follow(u, order, M12_SEC)
        held = (await e.get(u, f"/v1/holds/{hold}")).json()
        check_quiet(body["status"] == "PAYMENT_FAILED" and held["attempts_left"] == 3,
                    f"{body} {held}")
    seconds = time.time() - saved["at"]
    check(True, f"S2 6b: {len(saved['uncertain'])} charges that never existed: PAYMENT_FAILED without counting an "
                f"attempt, {seconds:.0f} s later")
    u, hold = saved["kept"][0]

    async def paid() -> bool:
        r = await e.pay(u, hold, name="pay after outage")
        check_quiet(r.status in (200, 503), f"{r.status} {r.body!r}")
        return r.status == 200

    await eventually(paid, 45, "the breaker did not close")
    check(True, "breaker: the probe closes it and the hold that was kept is paid (200 PAID)")
    await e.status("CANCELLED")


async def run(phase: str) -> None:
    try:
        await {"main": main_phase, "down": down_phase, "recover": recover_phase}[phase]()
    finally:
        await faults(mode="normal", approval_rate=0.8)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="verify_h3")
    parser.add_argument("phase", choices=["main", "down", "recover"])
    asyncio.run(run(parser.parse_args().phase))
