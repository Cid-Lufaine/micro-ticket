"""Experiment 4 (K7): Unauthorised-access verification against the deployed TicketGuard stacks.

Run via: bash scripts/verify_access.sh

Exercises every access-control boundary through api-gateway (HTTP -> api-gateway -> event-gateway / services):
  A. Unauthenticated requests on protected routes -> 401 unauthorized; the same for forged tokens (A2, M11)
  B. Another user reading, cancelling or checking out an active hold -> 404 not_found
  C. Another user reading an order or cancelling a ticket -> 404 not_found;
     payer (not holder) cancelling a gifted ticket (R12) -> 403 not_ticket_holder
  D. Ordinary user token calling manager routes -> 403 forbidden
  E. Another manager reading, pausing, repricing or cancelling someone else's event -> 404 not_found
  F. Sender or third party accepting someone else's friend request, or deleting a non-friend -> 404 not_found
  G. Internal-only routes (/internal/v1/payments, /internal/v1/accounts) unreachable via api-gateway -> 404
"""
from __future__ import annotations

import base64
import json
import os
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt

from stubkit import iso
from ticketguard_common.auth import issue_service_token

GATEWAY = os.environ.get("GATEWAY_URL", "http://api-gateway:8080")
AUTH_INTERNAL = os.environ.get("AUTH_URL", "http://auth-service:8000")
PSP_URL = os.environ.get("PSP_URL", "http://psp-sim:8000")
PASSWORD = "TicketGuard2026"

RESULTS: list[tuple[str, str, int, str]] = []


def fail(msg: str) -> None:
    raise SystemExit(f"FAIL: {msg}")


def bearer(token: str, *, event_id: str | None = None, pass_id: str | None = None,
           idem_key: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}", "X-Request-ID": str(uuid.uuid4())}
    if event_id:
        headers["X-Event-ID"] = event_id
    if pass_id:
        headers["X-Admission-Pass"] = pass_id
    if idem_key:
        headers["Idempotency-Key"] = idem_key
    return headers


def assert_denied(label: str, resp: httpx.Response, expected_status: int,
                  expected_code: str | None = None) -> None:
    ct = resp.headers.get("content-type", "")
    body = resp.json() if "json" in ct and resp.text else {}
    code = body.get("code", "-")
    if resp.status_code != expected_status:
        fail(f"{label}: expected HTTP {expected_status}, got {resp.status_code} ({resp.text})")
    if expected_code is not None:
        if "application/problem+json" not in ct:
            fail(f"{label}: expected application/problem+json, got {ct!r}")
        if code != expected_code:
            fail(f"{label}: expected code={expected_code!r}, got {code!r} ({resp.text})")
    RESULTS.append((label, f"{resp.request.method} {resp.request.url.path}", resp.status_code, code))
    print(f"OK  [{resp.status_code} {code}] {label}", flush=True)


def login(gw: httpx.Client, email: str) -> tuple[str, str]:
    r = gw.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    if r.status_code != 200:
        fail(f"login {email}: {r.status_code} {r.text}")
    data = r.json()
    return data["access_token"], data["user"]["user_id"]


def seed_account(auth: httpx.Client, gw: httpx.Client, email: str, role: str) -> tuple[str, str]:
    token = issue_service_token(
        os.environ["SERVICE_TOKEN_SECRET"], issuer="verify-access",
        audience="auth-service", scope="accounts:seed",
    )
    r = auth.post("/internal/v1/accounts", headers={"Authorization": f"Bearer {token}"},
                  json={"email": email, "password": PASSWORD, "role": role, "verified": True})
    if r.status_code != 201:
        fail(f"seed {email}: {r.status_code} {r.text}")
    return login(gw, email)


def create_published_event(gw: httpx.Client, mgr_token: str) -> tuple[str, str]:
    venues = gw.get("/v1/venues", params={"city": "GDL"}).json()["items"]
    theater = next(v for v in venues if v["shape"] == "theater")
    plan = gw.get(f"/v1/venues/{theater['id']}/plan").json()
    zone_id = plan["zones"][0]["zone_id"]
    prices = [{"zone_id": z["zone_id"], "amount_minor": z["default_price_minor"]} for z in plan["zones"]]
    now = datetime.now(UTC)
    created = None
    for extra_days in range(45, 365):
        starts = now + timedelta(days=extra_days)
        body = {
            "venue_id": theater["id"],
            "title": f"Access Check {uuid.uuid4().hex[:6]}",
            "genre": "rock",
            "event_date": (starts - timedelta(hours=6)).date().isoformat(),
            "starts_at": iso(starts),
            "sale_opens_at": iso(now - timedelta(seconds=5)),
            "queue_opens_at": iso(now - timedelta(seconds=10)),
            "cancellation_window_hours": 48,
            "prices": prices,
        }
        r = gw.post("/v1/manager/events", headers=bearer(mgr_token), json=body)
        if r.status_code == 201:
            created = r.json()
            break
        if r.status_code != 409 or r.json().get("code") != "venue_date_taken":
            fail(f"create event: {r.status_code} {r.text}")
    if created is None:
        fail("could not find a free date for test event")
    pub = gw.post(f"/v1/manager/events/{created['id']}/publish", headers=bearer(mgr_token))
    if pub.status_code != 200:
        fail(f"publish event: {pub.status_code} {pub.text}")
    return created["id"], zone_id


def wait_admitted(gw: httpx.Client, event_id: str, token: str) -> str:
    deadline = time.monotonic() + 30
    entry = None
    while time.monotonic() < deadline:
        r = gw.post(f"/v1/queues/{event_id}/entries", headers=bearer(token))
        if r.status_code in (200, 202):
            entry = r.json()
            break
        time.sleep(0.4)
    if entry is None:
        fail("timed out waiting for event to open in queue-service")
    while entry["status"] != "ADMITTED":
        if time.monotonic() > deadline:
            fail(f"timed out waiting for admission (last={entry})")
        time.sleep(0.3)
        entry = gw.get(f"/v1/queues/{event_id}/entries/{entry['entry_id']}", headers=bearer(token)).json()
    return entry["admission_pass"]


def create_hold(gw: httpx.Client, event_id: str, token: str, pass_id: str,
                seats: list[dict[str, str]]) -> dict:
    deadline = time.monotonic() + 20
    idem = str(uuid.uuid4())
    while time.monotonic() < deadline:
        r = gw.post(
            "/v1/holds",
            headers=bearer(token, event_id=event_id, pass_id=pass_id, idem_key=idem),
            json={"event_id": event_id, "seats": seats},
        )
        if r.status_code == 201:
            return r.json()
        code = r.json().get("code") if "json" in r.headers.get("content-type", "") else None
        if code in ("admission_not_ready", "sale_not_open"):
            time.sleep(0.5)
            continue
        fail(f"create hold: {r.status_code} {r.text}")
    fail("timed out waiting for reservation-service to accept hold")
    raise AssertionError("unreachable")


def wait_profile(gw: httpx.Client, token: str) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if gw.get("/v1/profile/me", headers=bearer(token)).status_code == 200:
            return
        time.sleep(0.3)
    fail("timed out waiting for profile-service to consume user.registered")


def set_psp_faults(psp: httpx.Client, *, approval_rate: float) -> None:
    r = psp.post("/psp/admin/faults", json={"mode": "normal", "approval_rate": approval_rate,
                                            "delay_min_ms": 0, "delay_max_ms": 0})
    if r.status_code != 200:
        fail(f"psp faults: {r.status_code} {r.text}")


def main() -> None:
    run_id = uuid.uuid4().hex[:8]
    with (
        httpx.Client(base_url=GATEWAY, timeout=15.0) as gw,
        httpx.Client(base_url=AUTH_INTERNAL, timeout=15.0) as auth,
        httpx.Client(base_url=PSP_URL, timeout=15.0) as psp,
    ):
        set_psp_faults(psp, approval_rate=1.0)
        try:
            # --- Setup: real accounts + real event + real hold/order/tickets ---
            ana_tok, ana_id = login(gw, "ana@ticketguard.test")
            bruno_tok, bruno_id = login(gw, "bruno@ticketguard.test")
            gab_tok, _ = login(gw, "gabriela@ticketguard.test")
            mgr1_tok, _ = login(gw, "manager@ticketguard.test")
            mgr2_tok, _ = seed_account(auth, gw, f"access-mgr-{run_id}@ticketguard.test", "manager")
            fresh_email = f"access-usr-{run_id}@ticketguard.test"
            fresh_tok, _ = seed_account(auth, gw, fresh_email, "user")
            wait_profile(gw, fresh_tok)
            # A new sender each time: an account can send 5 friend requests a day, and this check is repeated.
            sender_tok, sender_id = seed_account(auth, gw, f"access-snd-{run_id}@ticketguard.test", "user")
            wait_profile(gw, sender_tok)
            artist_tok, _ = seed_account(auth, gw, f"access-art-{run_id}@ticketguard.test", "artist")

            event_id, zone_id = create_published_event(gw, mgr1_tok)
            ana_pass = wait_admitted(gw, event_id, ana_tok)

            # A. Unauthenticated requests -> 401 unauthorized
            for path in ("/v1/profile/me", "/v1/friends", "/v1/tickets?role=holder", "/v1/manager/events"):
                assert_denied(f"Unauthenticated GET {path}", gw.get(path), 401, "unauthorized")

            # A2. Tokens not signed by auth-service -> 401 (M11)
            head, payload, signature = ana_tok.split(".")
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            other = base64.urlsafe_b64encode(json.dumps(claims | {"role": "manager"}).encode()).decode().rstrip("=")
            for what, forged in (("payload changed to manager", f"{head}.{other}.{signature}"),
                                 ("signed with another secret", jwt.encode(claims, "x" * 32, algorithm="HS256")),
                                 ("unsigned", jwt.encode(claims, None, algorithm="none"))):
                for path in ("/v1/profile/me", "/v1/manager/events", "/v1/tickets?role=holder"):
                    assert_denied(f"Forged token ({what}) GET {path}", gw.get(path, headers=bearer(forged)),
                                  401, "unauthorized")

            # B. Another user's active hold -> 404 not_found
            hold1 = create_hold(gw, event_id, ana_tok, ana_pass,
                                [{"seat_id": "Z1-R01-S01", "beneficiary_id": ana_id}])
            assert_denied(
                "Other user reads Ana's hold",
                gw.get(f"/v1/holds/{hold1['id']}", headers=bearer(gab_tok, event_id=event_id)),
                404, "not_found",
            )
            assert_denied(
                "Other user cancels Ana's hold",
                gw.delete(f"/v1/holds/{hold1['id']}", headers=bearer(gab_tok, event_id=event_id)),
                404, "not_found",
            )
            assert_denied(
                "Other user checks out Ana's hold",
                gw.post(
                    f"/v1/holds/{hold1['id']}/checkout",
                    headers=bearer(gab_tok, event_id=event_id, idem_key=str(uuid.uuid4())),
                    json={"payment_method": {"type": "simulated_card", "token": "tok_attack"}},
                ),
                404, "not_found",
            )
            still = gw.get(f"/v1/holds/{hold1['id']}", headers=bearer(ana_tok, event_id=event_id))
            if still.status_code != 200 or still.json()["status"] != "ACTIVE":
                fail(f"Ana's hold should remain ACTIVE, got {still.status_code} {still.text}")
            gw.delete(f"/v1/holds/{hold1['id']}", headers=bearer(ana_tok, event_id=event_id))

            # C. Another user's order & ticket (404) + payer vs holder cancellation (403, R12)
            hold2 = create_hold(gw, event_id, ana_tok, ana_pass, [
                {"seat_id": "Z1-R02-S01", "beneficiary_id": ana_id},
                {"seat_id": "Z1-R02-S02", "beneficiary_id": bruno_id},
            ])
            checkout = gw.post(
                f"/v1/holds/{hold2['id']}/checkout",
                headers=bearer(ana_tok, event_id=event_id, idem_key=str(uuid.uuid4())),
                json={"payment_method": {"type": "simulated_card", "token": "tok_ok"}},
            )
            if checkout.status_code != 200 or checkout.json()["status"] != "PAID":
                fail(f"checkout failed: {checkout.status_code} {checkout.text}")
            order_id = checkout.json()["order_id"]

            tickets_resp = gw.get("/v1/tickets", params={"role": "buyer", "limit": 50}, headers=bearer(ana_tok))
            if tickets_resp.status_code != 200:
                fail(f"list Ana's tickets: {tickets_resp.status_code} {tickets_resp.text}")
            tickets = tickets_resp.json()["items"]
            event_tickets = [t for t in tickets if t["event_id"] == event_id]
            ana_ticket = next(t for t in event_tickets if t["holder_id"] == ana_id)
            bruno_ticket = next(t for t in event_tickets if t["holder_id"] == bruno_id)

            assert_denied(
                "Other user reads Ana's order",
                gw.get(f"/v1/orders/{order_id}", headers=bearer(gab_tok, event_id=event_id)),
                404, "not_found",
            )
            assert_denied(
                "Other user reads Ana's ticket",
                gw.get(f"/v1/tickets/{ana_ticket['id']}", headers=bearer(gab_tok, event_id=event_id)),
                404, "not_found",
            )
            gab_tickets = gw.get("/v1/tickets", params={"role": "holder"}, headers=bearer(gab_tok)).json()["items"]
            if any(t["id"] in (ana_ticket["id"], bruno_ticket["id"]) for t in gab_tickets):
                fail("Other user's ticket list exposed Ana/Bruno's tickets")
            print("OK  [200 isolated] Other user's /v1/tickets excludes Ana & Bruno's tickets", flush=True)

            assert_denied(
                "Other user cancels Ana's ticket",
                gw.post(f"/v1/tickets/{ana_ticket['id']}/cancel",
                        headers=bearer(gab_tok, event_id=event_id)),
                404, "not_found",
            )
            assert_denied(
                "Payer (Ana) cancels gifted ticket held by Bruno (R12)",
                gw.post(f"/v1/tickets/{bruno_ticket['id']}/cancel",
                        headers=bearer(ana_tok, event_id=event_id)),
                403, "not_ticket_holder",
            )
            # Confirm Bruno's ticket is still ISSUED
            bruno_list = gw.get("/v1/tickets", params={"role": "holder"}, headers=bearer(bruno_tok)).json()["items"]
            found_bruno = next((t for t in bruno_list if t["id"] == bruno_ticket["id"]), None)
            if not found_bruno or found_bruno["status"] != "ISSUED":
                fail("Bruno's ticket should still be ISSUED after denied cancellations")

            # D. Manager routes with an ordinary user token -> 403 forbidden
            assert_denied(
                "User token lists manager events",
                gw.get("/v1/manager/events", headers=bearer(ana_tok)),
                403, "forbidden",
            )
            assert_denied(
                "User token creates manager event",
                gw.post("/v1/manager/events", headers=bearer(ana_tok), json={}),
                403, "forbidden",
            )
            assert_denied(
                "User token reads manager event",
                gw.get(f"/v1/manager/events/{event_id}", headers=bearer(ana_tok)),
                403, "forbidden",
            )
            assert_denied(
                "User token pauses manager event",
                gw.post(f"/v1/manager/events/{event_id}/pause", headers=bearer(ana_tok)),
                403, "forbidden",
            )
            assert_denied(
                "User token edits manager prices",
                gw.patch(f"/v1/manager/events/{event_id}/prices", headers=bearer(ana_tok),
                         json={"prices": [{"zone_id": zone_id, "amount_minor": 100}]}),
                403, "forbidden",
            )
            assert_denied(
                "User token cancels manager event",
                gw.post(f"/v1/manager/events/{event_id}/cancel", headers=bearer(ana_tok)),
                403, "forbidden",
            )

            # E. Another manager's event -> 404 not_found (owner isolation)
            mgr2_events = gw.get("/v1/manager/events", headers=bearer(mgr2_tok)).json()["items"]
            if any(e["id"] == event_id for e in mgr2_events):
                fail("Manager 2 listed Manager 1's event")
            print("OK  [200 isolated] Manager 2's /v1/manager/events excludes Manager 1's event", flush=True)

            assert_denied(
                "Manager 2 reads Manager 1's event",
                gw.get(f"/v1/manager/events/{event_id}", headers=bearer(mgr2_tok)),
                404, "not_found",
            )
            assert_denied(
                "Manager 2 pauses Manager 1's event",
                gw.post(f"/v1/manager/events/{event_id}/pause", headers=bearer(mgr2_tok)),
                404, "not_found",
            )
            assert_denied(
                "Manager 2 edits Manager 1's prices",
                gw.patch(f"/v1/manager/events/{event_id}/prices", headers=bearer(mgr2_tok),
                         json={"prices": [{"zone_id": zone_id, "amount_minor": 100}]}),
                404, "not_found",
            )
            assert_denied(
                "Manager 2 cancels Manager 1's event",
                gw.post(f"/v1/manager/events/{event_id}/cancel", headers=bearer(mgr2_tok)),
                404, "not_found",
            )
            ev_check = gw.get(f"/v1/manager/events/{event_id}", headers=bearer(mgr1_tok))
            if ev_check.status_code != 200 or ev_check.json()["status"] != "ON_SALE":
                fail(f"Manager 1's event should still be ON_SALE, got {ev_check.status_code} {ev_check.text}")

            # Artists and managers offer events: they cannot buy or have friends -> 403 forbidden
            for role, tok in (("Artist", artist_tok), ("Manager", mgr2_tok)):
                assert_denied(f"{role} joins a queue",
                              gw.post(f"/v1/queues/{event_id}/entries", headers=bearer(tok)), 403, "forbidden")
                assert_denied(f"{role} asks for the seat map",
                              gw.get(f"/v1/seat-map/{event_id}", headers=bearer(tok) | {"X-Event-ID": event_id}),
                              403, "forbidden")
                assert_denied(f"{role} reads friends", gw.get("/v1/friends", headers=bearer(tok)), 403, "forbidden")

            # F. Friend data and requests of another user -> 404 not_found
            req_resp = gw.post("/v1/friends/requests", headers=bearer(sender_tok), json={"email": fresh_email})
            if req_resp.status_code != 202:
                fail(f"send friend request: {req_resp.status_code} {req_resp.text}")
            incoming = gw.get("/v1/friends/requests", headers=bearer(fresh_tok)).json()["items"]
            req_id = next(r["request_id"] for r in incoming if r["sender_id"] == sender_id)

            assert_denied(
                "Sender tries to accept their own outgoing friend request",
                gw.post(f"/v1/friends/requests/{req_id}:accept", headers=bearer(sender_tok)),
                404, "not_found",
            )
            assert_denied(
                "Third party (Gabriela) tries to accept somebody else's friend request",
                gw.post(f"/v1/friends/requests/{req_id}:accept", headers=bearer(gab_tok)),
                404, "not_found",
            )
            assert_denied(
                "Non-friend (Gabriela) tries to delete Bruno from friends",
                gw.delete(f"/v1/friends/{bruno_id}", headers=bearer(gab_tok)),
                404, "not_found",
            )
            ana_friends = gw.get("/v1/friends?limit=100", headers=bearer(ana_tok)).json()["items"]
            if not any(f["friend_id"] == bruno_id for f in ana_friends):
                fail("Ana's friendship with Bruno disappeared")

            # G. Internal-only endpoints unreachable through api-gateway -> 404
            assert_denied(
                "Internal payment endpoint blocked at api-gateway",
                gw.post("/internal/v1/payments", headers=bearer(ana_tok), json={}),
                404,
            )
            assert_denied(
                "Internal accounts seed endpoint blocked at api-gateway",
                gw.post("/internal/v1/accounts", headers=bearer(ana_tok), json={}),
                404,
            )
        finally:
            set_psp_faults(psp, approval_rate=0.8)

    print(f"\nALL {len(RESULTS)} UNAUTHORISED-ACCESS CHECKS PASSED", flush=True)


if __name__ == "__main__":
    main()
