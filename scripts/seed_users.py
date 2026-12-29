"""Bulk 500-user seed for TicketGuard (K6): accounts in auth-service, profiles and invitations in profile-service.

Called automatically by scripts/seeder.py during stack startup (controlled by SEED_USERS, default 500),
and can also be executed standalone:

  python seed_users.py --users 500

All data flows strictly through each service's HTTP API (no direct database writes):
  - Accounts are created in auth-service (Argon2id + outbox -> user.registered -> profile-service).
  - Profile metadata (name, phone, city) and pending / R5 external invitations go through profile-service.
  - The social graph (respecting R4 <= 50 friends per user, with alice@ticketguard.test at 49/50) is
    returned for demo.json so profile-demo-seed backdates the friendships 30 days via profile-service's outbox.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import time
import unicodedata
from pathlib import Path
from typing import Any

import httpx

from ticketguard_common.auth import issue_service_token

DEFAULT_TOTAL_USERS = 500
DEFAULT_SEED = 2026
MAX_FRIENDS = 50
DOMAIN = "ticketguard.test"
PASSWORD = "TicketGuard2026"
DEMO = Path("/demo/demo.json")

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

FRENCH_CITIES = ("Pau", "Bordeaux", "Toulouse", "Paris", "Lyon", "Bayonne", "Biarritz", "Nantes", "Marseille")
CITIES = [
    *FRENCH_CITIES,
    "Mexico City", "Monterrey", "Guadalajara", "Puebla", "Querétaro", "Mérida",
    "Madrid", "Barcelona", "Valencia", "Bilbao", "San Sebastián",
]

SHOWCASE_ACCOUNTS = [
    ("alice", "user", "Alice Dupont", "+33 6 10 20 30 01", "Pau"),
    ("bob", "user", "Bob Ramírez", "+33 6 10 20 30 02", "Bordeaux"),
    ("charlie", "user", "Charlie Moreau", "+33 6 10 20 30 03", "Toulouse"),
    ("diana", "user", "Diana Mendoza", "+52 55 1234 0004", "Mexico City"),
    ("manager2", "manager", "Sofía Organizador", "+33 6 99 00 00 01", "Paris"),
    ("organizer", "manager", "Miguel Promotor", "+52 55 9900 0002", "Mexico City"),
]


def _ascii_slug(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return "".join(ch for ch in plain.lower() if ch.isalnum())


def build_users(
    count: int,
    existing_emails: set[str],
    *,
    domain: str = DOMAIN,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    """Deterministically builds `count` extra user specs avoiding collisions with `existing_emails`."""
    if count <= 0:
        return []
    rng = random.Random(seed)
    used = {e.strip().lower() for e in existing_emails}
    users: list[dict[str, Any]] = []

    for local, role, name, phone, city in SHOWCASE_ACCOUNTS:
        if len(users) >= count:
            break
        address = f"{local}@{domain}"
        if address in used:
            continue
        used.add(address)
        users.append({
            "email": address, "role": role, "verified": True,
            "name": name, "phone": phone, "city": city,
        })

    idx = 1
    while len(users) < count:
        first = rng.choice(FIRST_NAMES)
        last = rng.choice(LAST_NAMES)
        city = rng.choice(CITIES)
        address = f"{_ascii_slug(first)}.{_ascii_slug(last)}.{idx:03d}@{domain}"
        idx += 1
        while address in used:
            address = f"{_ascii_slug(first)}.{_ascii_slug(last)}.{rng.randint(1000, 9999)}@{domain}"
        used.add(address)
        prefix = "+33 6" if city in FRENCH_CITIES else "+52 55"
        phone = f"{prefix} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)}"
        role = "manager" if len(users) < 10 else "user"
        users.append({
            "email": address, "role": role, "verified": True,
            "name": f"{first} {last}", "phone": phone, "city": city,
        })

    return users


def build_social_graph(
    users: list[dict[str, Any]],
    *,
    domain: str = DOMAIN,
    seed: int = DEFAULT_SEED,
    max_friends: int = MAX_FRIENDS,
) -> tuple[dict[str, list[str]], list[tuple[str, str]], list[tuple[str, str]]]:
    """Builds a deterministic city-clustered friend graph respecting R4 (<= max_friends per user).

    Returns (adjacency_by_user_id, pending_requests, external_r5_invitations).
    """
    rng = random.Random(seed + 1)
    adj: dict[str, set[str]] = {u["user_id"]: set() for u in users}
    regular = [u for u in users if u.get("role") == "user"]
    if len(regular) < 2:
        return {uid: [] for uid in adj}, [], []

    by_email = {u["email"]: u["user_id"] for u in regular}
    by_city: dict[str, list[str]] = {}
    for u in regular:
        by_city.setdefault(u.get("city") or "", []).append(u["user_id"])
    all_uids = [u["user_id"] for u in regular]
    email_of = {u["user_id"]: u["email"] for u in regular}

    def connect(u1: str, u2: str, cap: int = max_friends) -> bool:
        if u1 == u2 or u2 in adj[u1]:
            return False
        if len(adj[u1]) >= cap or len(adj[u2]) >= cap:
            return False
        adj[u1].add(u2)
        adj[u2].add(u1)
        return True

    # Showcase hub: alice@ticketguard.test at 49 friends (1 below R4's limit of 50)
    alice_id = by_email.get(f"alice@{domain}")
    alice_target = min(max_friends - 1, max(0, len(regular) - 6))
    if alice_id and alice_target > 0:
        candidates = [u for u in all_uids if u != alice_id]
        rng.shuffle(candidates)
        for cand in candidates:
            if len(adj[alice_id]) >= alice_target:
                break
            connect(alice_id, cand, cap=max_friends - 1)

    hub_targets = {
        by_email.get(f"bob@{domain}"): min(25, len(regular) - 1),
        by_email.get(f"charlie@{domain}"): min(18, len(regular) - 1),
        by_email.get(f"diana@{domain}"): min(12, len(regular) - 1),
    }
    for hub_id, target in hub_targets.items():
        if not hub_id:
            continue
        candidates = [u for u in all_uids if u != hub_id and u != alice_id]
        rng.shuffle(candidates)
        for cand in candidates:
            if len(adj[hub_id]) >= target:
                break
            connect(hub_id, cand, cap=max_friends - 2)

    pinned = {alice_id, *hub_targets.keys()} - {None}
    for u in regular:
        uid = u["user_id"]
        if uid in pinned:
            continue
        roll = rng.random()
        if roll < 0.08:
            target = rng.randint(0, 2)
        elif roll < 0.14:
            target = rng.randint(15, 25)
        else:
            target = rng.randint(4, 10)
        same_city = by_city.get(u.get("city") or "", [])
        attempts = 0
        while len(adj[uid]) < target and attempts < target * 5:
            attempts += 1
            other = rng.choice(same_city) if same_city and rng.random() < 0.60 else rng.choice(all_uids)
            if other == alice_id:
                continue  # keep Alice pinned at alice_target (49)
            connect(uid, other, cap=max_friends)

    pending_requests: list[tuple[str, str]] = []
    seen_pending: set[tuple[str, str]] = set()
    if alice_id:
        non_friends = [u for u in all_uids if u != alice_id and u not in adj[alice_id]]
        for sender in rng.sample(non_friends, min(5, len(non_friends))):
            pending_requests.append((sender, email_of[alice_id]))
            seen_pending.add((sender, alice_id))

    for _ in range(min(20, len(regular))):
        u1, u2 = rng.sample(all_uids, 2)
        if u2 in adj[u1] or (u1, u2) in seen_pending or len(adj[u1]) >= max_friends:
            continue
        pending_requests.append((u1, email_of[u2]))
        seen_pending.add((u1, u2))

    external_invitations: list[tuple[str, str]] = []
    for k in range(1, 11):
        sender = alice_id if (alice_id and k <= 3) else rng.choice(all_uids)
        if len(adj[sender]) >= max_friends:
            continue
        external_invitations.append((sender, f"invited.{k:02d}@external.test"))

    return {uid: sorted(friends) for uid, friends in adj.items()}, pending_requests, external_invitations


async def _seed_async(
    users: list[dict[str, Any]],
    *,
    auth_url: str,
    profile_url: str,
    password: str,
    service_token_secret: str,
    domain: str = DOMAIN,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    if not users:
        return []

    auth_sem = asyncio.Semaphore(8)  # matches auth-service's Argon2id hash_concurrency
    profile_sem = asyncio.Semaphore(16)
    seed_token = issue_service_token(
        service_token_secret, issuer="seeder", audience="auth-service", scope="accounts:seed"
    )

    async with (
        httpx.AsyncClient(base_url=auth_url, timeout=30.0) as auth,
        httpx.AsyncClient(base_url=profile_url, timeout=30.0) as profile,
    ):
        async def create_account(spec: dict[str, Any]) -> None:
            async with auth_sem:
                body = {"email": spec["email"], "password": password}
                if spec["role"] == "user" and spec["verified"]:
                    r = await auth.post("/v1/auth/register", json=body)
                else:
                    r = await auth.post(
                        "/internal/v1/accounts",
                        headers={"Authorization": f"Bearer {seed_token}"},
                        json=body | {"role": spec["role"], "verified": spec["verified"]},
                    )
                if r.status_code == 201:
                    spec["user_id"] = r.json()["user_id"]
                    return
                if r.status_code == 409:
                    login_resp = await auth.post("/v1/auth/login", json=body)
                    if login_resp.status_code == 200:
                        spec["user_id"] = login_resp.json()["user"]["user_id"]
                        return
                raise RuntimeError(f"Failed to seed {spec['email']}: {r.status_code} {r.text}")

        await asyncio.gather(*(create_account(u) for u in users))

        tokens: dict[str, str] = {}

        async def login(spec: dict[str, Any]) -> None:
            async with auth_sem:
                r = await auth.post("/v1/auth/login", json={"email": spec["email"], "password": password})
            r.raise_for_status()
            tokens[spec["user_id"]] = r.json()["access_token"]

        await asyncio.gather(*(login(u) for u in users))

        async def sync_profile(spec: dict[str, Any]) -> None:
            headers = {"Authorization": f"Bearer {tokens[spec['user_id']]}"}
            payload = {"name": spec["name"], "phone": spec["phone"], "city": spec["city"]}
            deadline = time.monotonic() + 90.0
            async with profile_sem:
                while True:
                    r = await profile.patch("/v1/profile/me", json=payload, headers=headers)
                    if r.status_code == 200:
                        return
                    if r.status_code != 404 or time.monotonic() > deadline:
                        raise RuntimeError(
                            f"Failed to update profile for {spec['email']}: {r.status_code} {r.text}"
                        )
                    await asyncio.sleep(0.5)

        await asyncio.gather(*(sync_profile(u) for u in users))

        adj, pending_requests, external_invitations = build_social_graph(
            users, domain=domain, seed=seed
        )

        async def send_request(sender_id: str, recipient_email: str) -> None:
            headers = {"Authorization": f"Bearer {tokens[sender_id]}"}
            async with profile_sem:
                r = await profile.post("/v1/friends/requests", json={"email": recipient_email}, headers=headers)
                if r.status_code not in (202, 409):
                    raise RuntimeError(
                        f"Friend request {sender_id} -> {recipient_email}: {r.status_code} {r.text}"
                    )

        await asyncio.gather(*(
            send_request(sender_id, recipient_email)
            for sender_id, recipient_email in [*pending_requests, *external_invitations]
        ))

    pair_count = sum(len(v) for v in adj.values()) // 2
    print(
        f"Seeded {len(users)} extra users (password {password}): {pair_count} friendships queued for "
        f"profile-demo-seed, {len(pending_requests)} pending requests, "
        f"{len(external_invitations)} external invitations (R5)."
    )
    return [
        {
            "user_id": u["user_id"],
            "name": u["name"],
            "email": u["email"],
            "role": u["role"],
            "friends": adj[u["user_id"]],
        }
        for u in users
    ]


def seed_extra_users(
    existing_profiles: list[dict[str, Any]],
    *,
    auth_url: str,
    profile_url: str,
    password: str = PASSWORD,
    service_token_secret: str,
    target_total: int | None = None,
    domain: str = DOMAIN,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    """Seeds extra users up to `target_total` (env SEED_USERS, default 500) and returns demo.json profile entries."""
    if target_total is None:
        raw = os.environ.get("SEED_USERS", str(DEFAULT_TOTAL_USERS))
        target_total = max(0, int(raw))
    needed = max(0, target_total - len(existing_profiles))
    if needed == 0:
        return []
    existing_emails = {p["email"] for p in existing_profiles}
    specs = build_users(needed, existing_emails, domain=domain, seed=seed)
    return asyncio.run(
        _seed_async(
            specs,
            auth_url=auth_url,
            profile_url=profile_url,
            password=password,
            service_token_secret=service_token_secret,
            domain=domain,
            seed=seed,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="seed_users", description="Seed up to N TicketGuard users via HTTP APIs")
    parser.add_argument("--users", type=int, default=DEFAULT_TOTAL_USERS, help="target total users (default 500)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="PRNG seed for deterministic graph")
    parser.add_argument("--demo", type=Path, default=DEMO, help="path to demo.json to update (if present)")
    args = parser.parse_args()

    demo: dict[str, Any] = json.loads(args.demo.read_text(encoding="utf-8")) if args.demo.exists() else {}
    existing = demo.get("profiles", [])
    extra = seed_extra_users(
        existing,
        auth_url=os.environ.get("AUTH_URL", "http://auth-service:8000"),
        profile_url=os.environ.get("PROFILE_URL", "http://profile-service:8000"),
        password=PASSWORD,
        service_token_secret=os.environ["SERVICE_TOKEN_SECRET"],
        target_total=args.users,
        seed=args.seed,
    )
    if extra and args.demo.exists():
        demo["profiles"] = [*existing, *extra]
        tmp = args.demo.with_suffix(".tmp")
        tmp.write_text(json.dumps(demo, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(args.demo)


if __name__ == "__main__":
    main()
