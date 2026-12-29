"""Purchase with its own X-Request-ID in the hold and the payment; started by scripts/verify_logs.sh."""
import asyncio
import json
import sys
import uuid

import verify_h3
from stubkit import stable_id
from verify_h1 import check


async def main(request_id: str) -> None:
    await verify_h3.approve(1)
    e = verify_h3.Sale("logs", 4)
    await e.open()
    user = stable_id(f"logs-{uuid.uuid4()}")
    await e.admit([user])
    common = {"X-Event-ID": e.id, "X-Request-ID": request_id, "Content-Type": "application/json"}
    body = {"event_id": e.id, "seats": [{"seat_id": "Z1-R01-S01", "beneficiary_id": user}]}
    r = await e.http.send("hold", "POST", "/v1/holds", user, json.dumps(body).encode(), common | {
        "Idempotency-Key": str(uuid.uuid4()), "X-Admission-Pass": e.entries[user]["admission_pass"]})
    check(r.status == 201, f"hold with X-Request-ID: {r.status}")
    r = await e.http.send(
        "pay", "POST", f"/v1/holds/{r.json()['id']}/checkout", user,
        json.dumps({"payment_method": {"type": "simulated_card", "token": "tok_ok"}}).encode(),
        common | {"Idempotency-Key": str(uuid.uuid4())})
    check(r.status == 200 and r.json()["status"] == "PAID", f"payment with X-Request-ID: {r.status}")
    await e.status("CANCELLED")
    await verify_h3.faults(mode="normal", approval_rate=0.8, delay_min_ms=100, delay_max_ms=500)


asyncio.run(main(sys.argv[1]))
