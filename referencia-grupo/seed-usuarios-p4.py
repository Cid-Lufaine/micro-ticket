#!/usr/bin/env python3
"""Seed realistic data into TicketGuard P4 microservices (~500 users + friend graph + payments).

Hybrid strategy (pure Python 3 standard library — no pip dependencies needed):
  1. Live API + RabbitMQ showcase: creates 20 real accounts via HTTP APIs, exercising
     Argon2id, Outbox -> RabbitMQ -> profile-service consumer, token rotation,
     password reset tokens, friend requests/accepts/removals, psp-sim payments,
     refunds, and RabbitMQ ticket.cancelled consumption.
  2. Bulk scale to target users (default 500): reuses a genuine Argon2id hash from
     auth_db (so ALL 500 users can log in with the demo password) and populates a
     realistic social graph (~2,000 friendships, pending/expired/R5 requests) and
     historical payments respecting every DB constraint and business rule (R4 <= 50).

Usage:
  python3 scripts/seed.py --users 500
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

AUTH_URL = "http://localhost:8001"
PROFILE_URL = "http://localhost:8002"
PAYMENT_URL = "http://localhost:8003"
RABBIT_API_URL = "http://localhost:15672"
RABBIT_EXCHANGE = "ticketguard.events"
SERVICE_TOKEN = "seed-demo-service-token"
DEMO_PASSWORD = "TicketGuard2026!"

AUTH_DB_CONTAINER = "p4-microservices-auth_db-1"
PROFILE_DB_CONTAINER = "p4-microservices-profile_db-1"
PAYMENT_DB_CONTAINER = "p4-microservices-payment_db-1"

FIRST_NAMES = [
    "Alice", "Bob", "Charlie", "Diana", "Mateo", "Sofia", "Lucas", "Camila",
    "Hugo", "Valentina", "Leo", "Emma", "Diego", "Chloé", "Sebastián", "Léa",
    "Alejandro", "Manon", "Santiago", "Inès", "Gabriel", "Lucía", "Nicolás", "Jade",
    "Daniel", "Martina", "Pablo", "Paula", "Tomás", "Elena", "Adrián", "Clara",
    "Miguel", "Mario", "Makoto", "Tzyy", "Andrés", "Fernanda", "Carlos", "Valeria",
    "Javier", "Mariana", "Luis", "Andrea", "Emilio", "Renata", "Jorge", "Regina",
    "Antoine", "Camille", "Théo", "Sarah", "Nathan", "Julie", "Louis", "Anaïs",
    "Rafael", "Ximena", "Iker", "Natalia", "Enzo", "Pauline", "Maxime", "Laura",
]

LAST_NAMES = [
    "García", "Martínez", "López", "Hernández", "González", "Pérez", "Rodríguez",
    "Sánchez", "Ramírez", "Cruz", "Flores", "Gómez", "Morales", "Vázquez", "Jiménez",
    "Reyes", "Díaz", "Torres", "Gutiérrez", "Ruiz", "Mendoza", "Chavarría", "Vélez",
    "Martin", "Bernard", "Dubois", "Thomas", "Robert", "Richard", "Petit", "Durand",
    "Leroy", "Moreau", "Simon", "Laurent", "Lefebvre", "Michel", "David", "Bertrand",
    "Roux", "Vincent", "Fournier", "Morel", "Girard", "André", "Mercier", "Dupont",
    "Mathiot", "Yang", "Tanaka", "Sato", "Silva", "Costa", "Rossi", "Bianchi",
]

CITIES = [
    "Pau", "Bordeaux", "Toulouse", "Paris", "Lyon", "Bayonne", "Biarritz", "Nantes",
    "Ciudad de México", "Monterrey", "Guadalajara", "Puebla", "Querétaro", "Mérida",
    "Madrid", "Barcelona", "Valencia", "Bilbao", "San Sebastián", "Marseille",
]

DEMO_ACCOUNTS = [
    ("alice@ticketguard.com", "user", "Alice Dupont", "+33 6 10 20 30 01", "Pau"),
    ("bob@ticketguard.com", "user", "Bob Ramírez", "+33 6 10 20 30 02", "Bordeaux"),
    ("charlie@ticketguard.com", "user", "Charlie Moreau", "+33 6 10 20 30 03", "Toulouse"),
    ("diana@ticketguard.com", "user", "Diana Mendoza", "+52 55 1234 0004", "Ciudad de México"),
    ("eva@ticketguard.com", "user", "Eva Laurent", "+33 6 10 20 30 05", "Paris"),
    ("frank@ticketguard.com", "user", "Frank Torres", "+52 81 1234 0006", "Monterrey"),
    ("grace@ticketguard.com", "user", "Grace Bernard", "+33 6 10 20 30 07", "Lyon"),
    ("hector@ticketguard.com", "user", "Héctor Vélez", "+52 33 1234 0008", "Guadalajara"),
    ("irene@ticketguard.com", "user", "Irene Girard", "+33 6 10 20 30 09", "Bayonne"),
    ("julian@ticketguard.com", "user", "Julián Navarro", "+34 612 345 010", "Madrid"),
    ("karla@ticketguard.com", "user", "Karla Flores", "+52 55 1234 0011", "Querétaro"),
    ("lucas.demo@ticketguard.com", "user", "Lucas Petit", "+33 6 10 20 30 12", "Biarritz"),
    ("maria.demo@ticketguard.com", "user", "María Jiménez", "+34 612 345 013", "Barcelona"),
    ("nico.demo@ticketguard.com", "user", "Nicolás Simon", "+33 6 10 20 30 14", "Pau"),
    ("olivia.demo@ticketguard.com", "user", "Olivia Cruz", "+52 55 1234 0015", "Puebla"),
    ("pablo.demo@ticketguard.com", "user", "Pablo Sánchez", "+34 612 345 016", "Valencia"),
    ("quentin.demo@ticketguard.com", "user", "Quentin Roux", "+33 6 10 20 30 17", "Nantes"),
    ("rosa.demo@ticketguard.com", "user", "Rosa Gutiérrez", "+52 99 1234 0018", "Mérida"),
    ("manager@ticketguard.com", "manager", "Sofía Organizador", "+33 6 99 00 00 01", "Paris"),
    ("organizer@ticketguard.com", "manager", "Miguel Promotor", "+52 55 9900 0002", "Ciudad de México"),
]


# ── HTTP / Docker helpers ────────────────────────────────────────────────────

def http_json(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, Any]:
    req_headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = raw
        return exc.code, parsed


def psql_exec(container: str, user: str, db: str, sql: str) -> str:
    proc = subprocess.run(
        ["docker", "exec", "-i", container, "psql", "-v", "ON_ERROR_STOP=1", "-U", user, "-d", db, "-qAt"],
        input=sql,
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"psql failed on {container}/{db}:\n{proc.stderr}")
    return proc.stdout.strip()


def sql_str(value: str | None) -> str:
    if value is None:
        return "NULL"
    return "'" + value.replace("'", "''") + "'"


def ordered_pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def publish_rabbitmq_event(routing_key: str, payload: dict[str, Any]) -> bool:
    creds = base64.b64encode(b"guest:guest").decode("ascii")
    status, resp = http_json(
        "POST",
        f"{RABBIT_API_URL}/api/exchanges/%2F/{RABBIT_EXCHANGE}/publish",
        body={
            "properties": {"content_type": "application/json", "delivery_mode": 2},
            "routing_key": routing_key,
            "payload": json.dumps(payload),
            "payload_encoding": "string",
        },
        headers={"Authorization": f"Basic {creds}"},
    )
    return status == 200 and isinstance(resp, dict) and resp.get("routed") is True


# ── Phase 1: Live API + RabbitMQ showcase ────────────────────────────────────

def run_live_api_showcase(rng: random.Random) -> dict[str, dict[str, Any]]:
    print("==> Phase 1: Live API + RabbitMQ showcase (20 accounts)...")
    users: dict[str, dict[str, Any]] = {}

    for email, role, name, phone, city in DEMO_ACCOUNTS:
        status, data = http_json(
            "POST",
            f"{AUTH_URL}/v1/auth/register",
            {"email": email, "password": DEMO_PASSWORD, "role": role},
        )
        if status == 201:
            user_id = data["user_id"]
        elif status == 409:
            # Already registered — look up user_id via login + profile or DB
            user_id = None
        else:
            raise RuntimeError(f"Register failed for {email}: {status} {data}")

        # Login to obtain JWT + refresh token
        st_login, tok = http_json(
            "POST",
            f"{AUTH_URL}/v1/auth/login",
            {"email": email, "password": DEMO_PASSWORD},
        )
        if st_login != 200:
            raise RuntimeError(f"Login failed for {email}: {st_login} {tok}")

        if user_id is None:
            # Decode JWT payload without external libs
            payload_b64 = tok["access_token"].split(".")[1]
            payload_b64 += "=" * (-len(payload_b64) % 4)
            user_id = json.loads(base64.urlsafe_b64decode(payload_b64))["sub"]

        users[email] = {
            "user_id": user_id,
            "email": email,
            "role": role,
            "name": name,
            "phone": phone,
            "city": city,
            "access_token": tok["access_token"],
            "refresh_token": tok["refresh_token"],
        }

    # Rotate refresh tokens for first 5 users so refresh_tokens has revoked + active rows
    for email in list(users.keys())[:5]:
        st, tok = http_json(
            "POST",
            f"{AUTH_URL}/v1/auth/refresh",
            {"refresh_token": users[email]["refresh_token"]},
        )
        if st == 200:
            users[email]["access_token"] = tok["access_token"]
            users[email]["refresh_token"] = tok["refresh_token"]

    # Create password_reset_tokens for 3 users
    for email in ["charlie@ticketguard.com", "diana@ticketguard.com", "eva@ticketguard.com"]:
        http_json("POST", f"{AUTH_URL}/v1/auth/password-reset", {"email": email})

    # Wait for RabbitMQ consumer in profile-service to create all 20 profiles
    print("    Waiting for RabbitMQ outbox -> profile-service consumer...")
    deadline = time.time() + 15.0
    ready = set()
    while time.time() < deadline and len(ready) < len(users):
        for email, u in users.items():
            if email in ready:
                continue
            st, _ = http_json(
                "GET",
                f"{PROFILE_URL}/v1/profile/me",
                headers={"Authorization": f"Bearer {u['access_token']}"},
            )
            if st == 200:
                ready.add(email)
        if len(ready) < len(users):
            time.sleep(0.3)
    print(f"    Profiles synced via RabbitMQ: {len(ready)}/{len(users)}")

    # Update profiles via PATCH /v1/profile/me
    for u in users.values():
        http_json(
            "PATCH",
            f"{PROFILE_URL}/v1/profile/me",
            {"name": u["name"], "phone": u["phone"], "city": u["city"]},
            headers={"Authorization": f"Bearer {u['access_token']}"},
        )

    # Real friend requests + accepts + 1 removal via API (populates profile_db.outbox)
    alice = users["alice@ticketguard.com"]
    bob = users["bob@ticketguard.com"]
    charlie = users["charlie@ticketguard.com"]
    diana = users["diana@ticketguard.com"]
    eva = users["eva@ticketguard.com"]

    api_pairs = [
        (alice, bob),
        (alice, charlie),
        (alice, diana),
        (bob, charlie),
        (charlie, diana),
        (diana, eva),
    ]
    for sender, receiver in api_pairs:
        http_json(
            "POST",
            f"{PROFILE_URL}/v1/friends/requests",
            {"email": receiver["email"]},
            headers={"Authorization": f"Bearer {sender['access_token']}"},
        )
        st, reqs = http_json(
            "GET",
            f"{PROFILE_URL}/v1/friends/requests?limit=50",
            headers={"Authorization": f"Bearer {receiver['access_token']}"},
        )
        if st == 200 and reqs:
            for item in reqs["items"]:
                if item["sender_id"] == sender["user_id"]:
                    http_json(
                        "POST",
                        f"{PROFILE_URL}/v1/friends/requests/{item['request_id']}:accept",
                        headers={"Authorization": f"Bearer {receiver['access_token']}"},
                    )
                    break

    # Remove one friendship (diana <-> eva) to generate a real friendship.removed event
    http_json(
        "DELETE",
        f"{PROFILE_URL}/v1/friends/{eva['user_id']}",
        headers={"Authorization": f"Bearer {diana['access_token']}"},
    )

    # Send 3 R5 external friend invitations (emails without accounts yet -> recipient_id NULL)
    for ext_email in [
        "amigo.pendiente1@externo.com",
        "amigo.pendiente2@externo.com",
        "invitado.r5@externo.com",
    ]:
        http_json(
            "POST",
            f"{PROFILE_URL}/v1/friends/requests",
            {"email": ext_email},
            headers={"Authorization": f"Bearer {alice['access_token']}"},
        )

    # Live payment-service calls (charges via psp-sim, idempotency replay, refunds, RabbitMQ ticket.cancelled)
    print("    Exercising payment-service + psp-sim + RabbitMQ ticket.cancelled...")
    succeeded_payments: list[dict[str, Any]] = []
    demo_list = list(users.values())
    for i in range(15):
        payer = demo_list[i % len(demo_list)]
        order_id = str(uuid.uuid4())
        idem_key = f"seed-live-order-{i:03d}"
        amount = rng.choice([45000, 89000, 120000, 185000, 250000])
        st, pay = http_json(
            "POST",
            f"{PAYMENT_URL}/internal/v1/payments",
            {
                "order_id": order_id,
                "idempotency_key": idem_key,
                "payer_id": payer["user_id"],
                "amount_minor": amount,
                "currency": rng.choice(["MXN", "EUR"]),
                "payment_token": f"tok_seed_{i:03d}",
            },
            headers={"X-Service-Token": SERVICE_TOKEN},
        )
        if st in (200, 201) and pay and pay.get("status") == "SUCCEEDED":
            succeeded_payments.append(pay)

    # Demonstrate idempotency replay on first key (returns 200 without re-charging PSP)
    http_json(
        "POST",
        f"{PAYMENT_URL}/internal/v1/payments",
        {
            "order_id": str(uuid.uuid4()),
            "idempotency_key": "seed-live-order-000",
            "payer_id": alice["user_id"],
            "amount_minor": 45000,
            "currency": "MXN",
            "payment_token": "tok_seed_000",
        },
        headers={"X-Service-Token": SERVICE_TOKEN},
    )

    # Partial refund via HTTP on first succeeded payment
    if len(succeeded_payments) >= 1:
        p0 = succeeded_payments[0]
        http_json(
            "POST",
            f"{PAYMENT_URL}/internal/v1/payments/{p0['payment_id']}/refunds",
            {
                "ticket_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"seed-refund-partial-{p0['payment_id']}")),
                "amount_minor": p0["amount_minor"] // 2,
                "reason": "user_cancelled_one_seat",
            },
            headers={"X-Service-Token": SERVICE_TOKEN},
        )

    # Trigger async refunds via RabbitMQ ticket.cancelled (populates payment_db.processed_messages)
    routed_count = 0
    for idx, p in enumerate(succeeded_payments[1:4], start=1):
        event_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"seed-ticket-cancelled-{p['payment_id']}-{idx}"))
        ticket_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"seed-ticket-{p['payment_id']}-{idx}"))
        ev = {
            "event_id": event_id,
            "type": "ticket.cancelled",
            "schema_version": "1",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "producer": "reservation-service",
            "data": {
                "ticket_id": ticket_id,
                "order_id": p["order_id"],
                "refund_amount_minor": p["amount_minor"],
                "reason": "event_cancelled_by_manager" if idx == 1 else "user_cancellation",
            },
        }
        if publish_rabbitmq_event("ticket.cancelled", ev):
            routed_count += 1
    if routed_count:
        time.sleep(0.8)
    print(f"    Published {routed_count} ticket.cancelled events to RabbitMQ")

    return users


# ── Phase 2: Bulk scale to target users + realistic friend network ───────────

def run_bulk_scale(target_users: int, seed: int, demo_users: dict[str, dict[str, Any]]) -> None:
    rng = random.Random(seed)
    now = datetime.now(timezone.utc)

    # Fetch genuine Argon2id hash for DEMO_PASSWORD from auth_db so EVERY seeded user can log in
    argon2_hash = psql_exec(
        AUTH_DB_CONTAINER,
        "auth_user",
        "auth_db",
        "SELECT password_hash FROM accounts WHERE email = 'alice@ticketguard.com' LIMIT 1;",
    )
    if not argon2_hash.startswith("$argon2"):
        raise RuntimeError("Could not read valid Argon2id hash from auth_db")

    existing_count = int(
        psql_exec(AUTH_DB_CONTAINER, "auth_user", "auth_db", "SELECT count(*) FROM accounts;")
    )
    needed = max(0, target_users - existing_count)
    print(f"==> Phase 2: Scaling from {existing_count} to {existing_count + needed} users (+{needed} bulk users)...")

    auth_account_rows: list[str] = []
    auth_outbox_rows: list[str] = []
    auth_refresh_rows: list[str] = []
    auth_reset_rows: list[str] = []
    profile_rows: list[str] = []
    profile_processed_rows: list[str] = []

    used_emails = set(
        psql_exec(AUTH_DB_CONTAINER, "auth_user", "auth_db", "SELECT email FROM accounts;").splitlines()
    )

    for i in range(1, needed + 1):
        first = rng.choice(FIRST_NAMES)
        last = rng.choice(LAST_NAMES)
        city = rng.choice(CITIES)
        clean_first = (
            first.lower()
            .replace("é", "e").replace("á", "a").replace("í", "i")
            .replace("ó", "o").replace("ú", "u").replace("è", "e").replace("ñ", "n")
        )
        clean_last = (
            last.lower()
            .replace("é", "e").replace("á", "a").replace("í", "i")
            .replace("ó", "o").replace("ú", "u").replace("è", "e").replace("ñ", "n")
        )
        email = f"{clean_first}.{clean_last}.{i:03d}@ticketguard.com"
        while email in used_emails:
            email = f"{clean_first}.{clean_last}.{rng.randint(1000, 9999)}@ticketguard.com"
        used_emails.add(email)

        uid = str(uuid.uuid4())
        event_id = str(uuid.uuid4())
        role = "manager" if i <= 8 else "user"
        created_at = now - timedelta(days=rng.randint(2, 120), hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
        created_iso = created_at.isoformat()
        pub_iso = (created_at + timedelta(milliseconds=rng.randint(120, 450))).isoformat()

        phone_prefix = "+33 6" if city in ("Pau", "Bordeaux", "Toulouse", "Paris", "Lyon", "Bayonne", "Biarritz", "Nantes", "Marseille") else "+52 55"
        phone = f"{phone_prefix} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)}"
        full_name = f"{first} {last}"

        auth_account_rows.append(
            f"({sql_str(uid)}, {sql_str(email)}, {sql_str(argon2_hash)}, {sql_str(role)}, true, {sql_str(created_iso)}, {sql_str(created_iso)})"
        )

        payload = {
            "event_id": event_id,
            "type": "user.registered",
            "schema_version": "1",
            "occurred_at": created_iso,
            "producer": "auth-service",
            "data": {
                "user_id": uid,
                "email": email,
                "role": role,
                "registered_at": created_iso,
            },
        }
        auth_outbox_rows.append(
            f"({sql_str(event_id)}, 'user.registered', 'user.registered', {sql_str(json.dumps(payload))}::jsonb, {sql_str(created_iso)}, {sql_str(pub_iso)})"
        )

        # ~35% of users have logged in at least once (some with a rotated/revoked refresh token too)
        if rng.random() < 0.35:
            rt_hash = hashlib.sha256(f"seed-rt-active-{uid}".encode()).hexdigest()
            exp_iso = (now + timedelta(days=rng.randint(1, 7))).isoformat()
            auth_refresh_rows.append(
                f"({sql_str(str(uuid.uuid4()))}, {sql_str(uid)}, {sql_str(rt_hash)}, {sql_str(exp_iso)}, NULL, {sql_str(now.isoformat())})"
            )
            if rng.random() < 0.4:
                old_hash = hashlib.sha256(f"seed-rt-revoked-{uid}".encode()).hexdigest()
                rev_iso = (now - timedelta(hours=rng.randint(1, 48))).isoformat()
                auth_refresh_rows.append(
                    f"({sql_str(str(uuid.uuid4()))}, {sql_str(uid)}, {sql_str(old_hash)}, {sql_str(exp_iso)}, {sql_str(rev_iso)}, {sql_str(created_iso)})"
                )

        # ~4% have used a password reset token historically
        if rng.random() < 0.04:
            prt_hash = hashlib.sha256(f"seed-prt-{uid}".encode()).hexdigest()
            req_at = now - timedelta(days=rng.randint(1, 30))
            used_at = req_at + timedelta(minutes=rng.randint(2, 35))
            auth_reset_rows.append(
                f"({sql_str(str(uuid.uuid4()))}, {sql_str(uid)}, {sql_str(prt_hash)}, {sql_str(used_at.isoformat())}, {sql_str((req_at + timedelta(hours=1)).isoformat())}, {sql_str(req_at.isoformat())})"
            )

        profile_rows.append(
            f"({sql_str(uid)}, {sql_str(email)}, {sql_str(full_name)}, {sql_str(phone)}, {sql_str(city)}, {sql_str(created_iso)}, {sql_str(created_iso)})"
        )
        profile_processed_rows.append(
            f"({sql_str(event_id)}, {sql_str(pub_iso)})"
        )

    if auth_account_rows:
        auth_sql = [
            "BEGIN;",
            "INSERT INTO accounts (user_id, email, password_hash, role, is_verified, created_at, updated_at) VALUES\n"
            + ",\n".join(auth_account_rows)
            + "\nON CONFLICT (email) DO NOTHING;",
            "INSERT INTO outbox (event_id, type, routing_key, payload, created_at, published_at) VALUES\n"
            + ",\n".join(auth_outbox_rows)
            + "\nON CONFLICT (event_id) DO NOTHING;",
        ]
        if auth_refresh_rows:
            auth_sql.append(
                "INSERT INTO refresh_tokens (token_id, user_id, token_hash, expires_at, revoked_at, created_at) VALUES\n"
                + ",\n".join(auth_refresh_rows)
                + "\nON CONFLICT (token_hash) DO NOTHING;"
            )
        if auth_reset_rows:
            auth_sql.append(
                "INSERT INTO password_reset_tokens (token_id, user_id, token_hash, used_at, expires_at, created_at) VALUES\n"
                + ",\n".join(auth_reset_rows)
                + "\nON CONFLICT (token_hash) DO NOTHING;"
            )
        auth_sql.append("COMMIT;")
        psql_exec(AUTH_DB_CONTAINER, "auth_user", "auth_db", "\n".join(auth_sql))

        prof_sql = [
            "BEGIN;",
            "INSERT INTO profiles (user_id, email, name, phone, city, created_at, updated_at) VALUES\n"
            + ",\n".join(profile_rows)
            + "\nON CONFLICT (user_id) DO NOTHING;",
            "INSERT INTO processed_messages (event_id, processed_at) VALUES\n"
            + ",\n".join(profile_processed_rows)
            + "\nON CONFLICT (event_id) DO NOTHING;",
            "COMMIT;",
        ]
        psql_exec(PROFILE_DB_CONTAINER, "profile_user", "profile_db", "\n".join(prof_sql))

    # ── Build realistic social graph across all profiles ──────────────────────
    print("==> Phase 3: Building realistic friend network (respecting R4 <= 50 & user_a < user_b)...")
    all_profiles_raw = psql_exec(
        PROFILE_DB_CONTAINER,
        "profile_user",
        "profile_db",
        "SELECT user_id, email, city FROM profiles ORDER BY created_at;",
    ).splitlines()

    all_profiles = []
    by_email: dict[str, str] = {}
    by_city: dict[str, list[str]] = {}
    for line in all_profiles_raw:
        if not line.strip():
            continue
        uid, email, city = (line.split("|") + [""])[:3]
        all_profiles.append((uid, email, city))
        by_email[email] = uid
        by_city.setdefault(city, []).append(uid)

    all_uids = [p[0] for p in all_profiles]
    email_of = {p[0]: p[1] for p in all_profiles}

    # Load existing friendships so we never exceed 50 or duplicate
    existing_pairs_raw = psql_exec(
        PROFILE_DB_CONTAINER,
        "profile_user",
        "profile_db",
        "SELECT user_a_id, user_b_id FROM friendships;",
    ).splitlines()
    edges: set[tuple[str, str]] = set()
    degree: dict[str, int] = {uid: 0 for uid in all_uids}
    for line in existing_pairs_raw:
        if not line.strip():
            continue
        a, b = line.split("|")
        edges.add((a, b))
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1

    new_friendships: list[tuple[str, str, str, datetime]] = []

    def try_add_friend(u1: str, u2: str, since_dt: datetime, max_deg: int = 50) -> bool:
        if u1 == u2:
            return False
        if degree[u1] >= max_deg or degree[u2] >= max_deg:
            return False
        a, b = ordered_pair(u1, u2)
        if (a, b) in edges:
            return False
        edges.add((a, b))
        degree[a] += 1
        degree[b] += 1
        new_friendships.append((a, b, u1, since_dt))
        return True

    # 1) Make Alice a showcase hub with EXACTLY 49 friends (1 away from R4 limit of 50!)
    alice_id = by_email.get("alice@ticketguard.com")
    if alice_id:
        candidates = [u for u in all_uids if u != alice_id]
        rng.shuffle(candidates)
        for cand in candidates:
            if degree[alice_id] >= 49:
                break
            # Mix of old friendships (>24h, valid for R4) and 3 very recent ones (<24h)
            if degree[alice_id] < 46:
                since = now - timedelta(days=rng.randint(2, 90), hours=rng.randint(0, 23))
            else:
                since = now - timedelta(hours=rng.randint(1, 18))
            try_add_friend(alice_id, cand, since, max_deg=49)

    # 2) Bob ~30 friends, Charlie ~20 friends, Diana ~15 friends
    for demo_email, target_deg in [
        ("bob@ticketguard.com", 30),
        ("charlie@ticketguard.com", 20),
        ("diana@ticketguard.com", 15),
    ]:
        uid = by_email.get(demo_email)
        if not uid:
            continue
        candidates = [u for u in all_uids if u != uid and u != alice_id]
        rng.shuffle(candidates)
        for cand in candidates:
            if degree[uid] >= target_deg:
                break
            since = now - timedelta(days=rng.randint(2, 85))
            try_add_friend(uid, cand, since, max_deg=48)

    # 3) Realistic city-clustered + random social graph for all remaining users
    #    ~15 popular users (20-35 friends), most users (4-12 friends), ~10% newcomers (0-2 friends)
    for uid, _, city in all_profiles:
        if uid in (
            by_email.get("alice@ticketguard.com"),
            by_email.get("bob@ticketguard.com"),
            by_email.get("charlie@ticketguard.com"),
            by_email.get("diana@ticketguard.com"),
        ):
            continue
        r = rng.random()
        if r < 0.08:
            target = rng.randint(0, 2)
        elif r < 0.14:
            target = rng.randint(20, 35)
        else:
            target = rng.randint(4, 12)

        same_city = by_city.get(city, [])
        attempts = 0
        while degree[uid] < target and attempts < target * 5:
            attempts += 1
            # 60% preference for friends in the same city (realistic clusters!)
            if same_city and rng.random() < 0.60:
                other = rng.choice(same_city)
            else:
                other = rng.choice(all_uids)
            if other == alice_id:
                continue  # Keep Alice pinned at 49 friends!
            since = now - timedelta(days=rng.randint(1, 90), hours=rng.randint(0, 23))
            try_add_friend(uid, other, since, max_deg=50)

    # Build SQL for friendships, accepted friend_requests, outbox events, and pending/expired/rejected requests
    fs_rows: list[str] = []
    fr_rows: list[str] = []
    prof_outbox_rows: list[str] = []

    for a, b, sender_id, since_dt in new_friendships:
        recipient_id = b if sender_id == a else a
        since_iso = since_dt.isoformat()
        req_created = (since_dt - timedelta(hours=rng.randint(1, 48))).isoformat()
        req_exp = (since_dt + timedelta(days=7)).isoformat()
        pub_iso = (since_dt + timedelta(milliseconds=250)).isoformat()
        ev_id = str(uuid.uuid4())

        fs_rows.append(
            f"({sql_str(str(uuid.uuid4()))}, {sql_str(a)}, {sql_str(b)}, {sql_str(since_iso)})"
        )
        fr_rows.append(
            f"({sql_str(str(uuid.uuid4()))}, {sql_str(sender_id)}, {sql_str(email_of[recipient_id])}, {sql_str(recipient_id)}, 'accepted', {sql_str(req_exp)}, {sql_str(req_created)})"
        )
        ev_payload = {
            "event_id": ev_id,
            "type": "friendship.created",
            "schema_version": "1",
            "occurred_at": since_iso,
            "producer": "profile-service",
            "data": {"user_id": sender_id, "friend_id": recipient_id, "since": since_iso},
        }
        prof_outbox_rows.append(
            f"({sql_str(ev_id)}, 'friendship.created', 'friendship.created', {sql_str(json.dumps(ev_payload))}::jsonb, {sql_str(since_iso)}, {sql_str(pub_iso)})"
        )

    # Add 120 pending requests (including 5 incoming to Alice so GET /v1/friends/requests is rich!)
    pending_added = 0
    if alice_id:
        non_friends = [u for u in all_uids if u != alice_id and ordered_pair(alice_id, u) not in edges]
        for sender in rng.sample(non_friends, min(5, len(non_friends))):
            created = now - timedelta(hours=rng.randint(1, 48))
            fr_rows.append(
                f"({sql_str(str(uuid.uuid4()))}, {sql_str(sender)}, 'alice@ticketguard.com', {sql_str(alice_id)}, 'pending', {sql_str((created + timedelta(days=7)).isoformat())}, {sql_str(created.isoformat())})"
            )
            pending_added += 1

    for _ in range(115):
        u1, u2 = rng.sample(all_uids, 2)
        if ordered_pair(u1, u2) in edges:
            continue
        status_choice = rng.choices(["pending", "rejected", "expired"], weights=[0.65, 0.20, 0.15])[0]
        if status_choice == "expired":
            created = now - timedelta(days=rng.randint(10, 30))
            expires = created + timedelta(days=7)
        else:
            created = now - timedelta(hours=rng.randint(1, 96))
            expires = created + timedelta(days=7)
        fr_rows.append(
            f"({sql_str(str(uuid.uuid4()))}, {sql_str(u1)}, {sql_str(email_of[u2])}, {sql_str(u2)}, {sql_str(status_choice)}, {sql_str(expires.isoformat())}, {sql_str(created.isoformat())})"
        )
        pending_added += 1

    # Add 25 R5 external invitations (recipient_id = NULL)
    for k in range(1, 26):
        sender = rng.choice(all_uids)
        created = now - timedelta(hours=rng.randint(1, 120))
        fr_rows.append(
            f"({sql_str(str(uuid.uuid4()))}, {sql_str(sender)}, {sql_str(f'invitado.externo.{k:02d}@correo.com')}, NULL, 'pending', {sql_str((created + timedelta(days=7)).isoformat())}, {sql_str(created.isoformat())})"
        )

    if fs_rows:
        graph_sql = [
            "BEGIN;",
            "INSERT INTO friendships (friendship_id, user_a_id, user_b_id, since) VALUES\n"
            + ",\n".join(fs_rows)
            + "\nON CONFLICT (user_a_id, user_b_id) DO NOTHING;",
            "INSERT INTO friend_requests (request_id, sender_id, recipient_email, recipient_id, status, expires_at, created_at) VALUES\n"
            + ",\n".join(fr_rows)
            + ";",
            "INSERT INTO outbox (event_id, type, routing_key, payload, created_at, published_at) VALUES\n"
            + ",\n".join(prof_outbox_rows)
            + "\nON CONFLICT (event_id) DO NOTHING;",
            "COMMIT;",
        ]
        psql_exec(PROFILE_DB_CONTAINER, "profile_user", "profile_db", "\n".join(graph_sql))

    # ── Phase 4: Historical payments + refunds for realistic payment_db ───────
    existing_payments = int(
        psql_exec(PAYMENT_DB_CONTAINER, "payment_user", "payment_db", "SELECT count(*) FROM payments;")
    )
    if existing_payments < 100:
        to_add = 100 - existing_payments
        print(f"==> Phase 4: Adding {to_add} historical payments + refunds to payment_db...")
        pay_rows: list[str] = []
        ref_rows: list[str] = []
        pay_outbox_rows: list[str] = []
        pay_proc_rows: list[str] = []

        for j in range(to_add):
            pid = str(uuid.uuid4())
            oid = str(uuid.uuid4())
            payer = rng.choice(all_uids)
            amount = rng.choice([35000, 50000, 75000, 120000, 180000, 240000, 320000])
            currency = rng.choice(["MXN", "EUR"])
            approved = rng.random() < 0.72
            status = "SUCCEEDED" if approved else "FAILED"
            failure_code = None if approved else rng.choice(["card_declined", "insufficient_funds"])
            created = now - timedelta(days=rng.randint(1, 60), hours=rng.randint(0, 23))
            created_iso = created.isoformat()
            pub_iso = (created + timedelta(milliseconds=220)).isoformat()

            # ~20% of succeeded payments have partial or full refunds
            if status == "SUCCEEDED" and rng.random() < 0.22:
                full = rng.random() < 0.6
                ref_amount = amount if full else amount // 2
                if full:
                    status = "REFUNDED"
                ref_time = (created + timedelta(hours=rng.randint(2, 72))).isoformat()
                ref_rows.append(
                    f"({sql_str(str(uuid.uuid4()))}, {sql_str(pid)}, {sql_str(str(uuid.uuid4()))}, {ref_amount}, {sql_str('cancellation' if not full else 'event_cancelled')}, 'SUCCEEDED', {sql_str(ref_time)})"
                )
                pay_proc_rows.append(
                    f"({sql_str(str(uuid.uuid4()))}, {sql_str(ref_time)})"
                )

            pay_rows.append(
                f"({sql_str(pid)}, {sql_str(oid)}, {sql_str(f'seed-hist-{pid}')}, {sql_str(payer)}, {amount}, {sql_str(currency)}, {sql_str(status)}, {sql_str(failure_code)}, {sql_str(f'ch_{pid[:8]}' if approved else None)}, {sql_str(created_iso)}, {sql_str(created_iso)})"
            )
            ev_id = str(uuid.uuid4())
            ev_payload = {
                "event_id": ev_id,
                "type": "payment.completed",
                "schema_version": "1",
                "occurred_at": created_iso,
                "producer": "payment-service",
                "data": {
                    "payment_id": pid,
                    "order_id": oid,
                    "status": "SUCCEEDED" if approved else "FAILED",
                    "failure_code": failure_code,
                },
            }
            pay_outbox_rows.append(
                f"({sql_str(ev_id)}, 'payment.completed', 'payment.completed', {sql_str(json.dumps(ev_payload))}::jsonb, {sql_str(created_iso)}, {sql_str(pub_iso)})"
            )

        pay_sql = [
            "BEGIN;",
            "INSERT INTO payments (payment_id, order_id, idempotency_key, payer_id, amount_minor, currency, status, failure_code, psp_charge_id, created_at, updated_at) VALUES\n"
            + ",\n".join(pay_rows)
            + "\nON CONFLICT (idempotency_key) DO NOTHING;",
        ]
        if ref_rows:
            pay_sql.append(
                "INSERT INTO refunds (refund_id, payment_id, ticket_id, amount_minor, reason, status, created_at) VALUES\n"
                + ",\n".join(ref_rows)
                + "\nON CONFLICT (ticket_id) DO NOTHING;"
            )
        pay_sql.append(
            "INSERT INTO outbox (event_id, type, routing_key, payload, created_at, published_at) VALUES\n"
            + ",\n".join(pay_outbox_rows)
            + "\nON CONFLICT (event_id) DO NOTHING;"
        )
        if pay_proc_rows:
            pay_sql.append(
                "INSERT INTO processed_messages (event_id, processed_at) VALUES\n"
                + ",\n".join(pay_proc_rows)
                + "\nON CONFLICT (event_id) DO NOTHING;"
            )
        pay_sql.append("COMMIT;")
        psql_exec(PAYMENT_DB_CONTAINER, "payment_user", "payment_db", "\n".join(pay_sql))


def print_summary() -> None:
    print("\n==> Final database counts:")
    for label, container, user, db, tables in [
        ("auth_db", AUTH_DB_CONTAINER, "auth_user", "auth_db", ["accounts", "refresh_tokens", "password_reset_tokens", "outbox"]),
        ("profile_db", PROFILE_DB_CONTAINER, "profile_user", "profile_db", ["profiles", "friend_requests", "friendships", "outbox", "processed_messages"]),
        ("payment_db", PAYMENT_DB_CONTAINER, "payment_user", "payment_db", ["payments", "refunds", "outbox", "processed_messages"]),
    ]:
        union_q = " UNION ALL ".join(f"SELECT '{t}', count(*) FROM {t}" for t in tables)
        out = psql_exec(container, user, db, union_q)
        print(f"\n  [{label}]")
        for line in out.splitlines():
            t, c = line.split("|")
            print(f"    {t:<24} {c}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed TicketGuard P4 microservices.")
    parser.add_argument("--users", type=int, default=500, help="Target total users (default: 500)")
    parser.add_argument("--seed", type=int, default=42, help="RNG seed for reproducibility (default: 42)")
    args = parser.parse_args()

    rng = random.Random(args.seed)
    t0 = time.time()
    demo_users = run_live_api_showcase(rng)
    run_bulk_scale(args.users, args.seed, demo_users)
    print_summary()
    print(f"\nDone in {time.time() - t0:.1f}s! Password for all seeded users: {DEMO_PASSWORD}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
