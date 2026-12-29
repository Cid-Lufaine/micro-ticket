"""Bulk famous-profile seed for TicketGuard (K6): accounts in auth-service, profiles and invitations in profile-service.

Called automatically by scripts/seeder.py during stack startup (controlled by SEED_USERS, default 500;
pass SEED_USERS=1120 or `--users 1120` to load all 1,000 famous users + 120 band/artist managers):

  python seed_users.py --users 500
  python seed_users.py --users 1120

All data flows strictly through each service's HTTP API (no direct database writes):
  - Accounts are created in auth-service (Argon2id + outbox -> user.registered -> profile-service).
  - Profile metadata (name, phone, city) and pending / R5 external invitations go through profile-service.
  - The social graph (respecting R4 <= 50 friends per user, with both >= 24 h eligible and < 24 h recent
    friendships) is returned for demo.json so profile-demo-seed (owned by profile-service) writes them
    through profile-service's outbox.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import time
from pathlib import Path
from typing import Any

import httpx

import famous_catalog
from ticketguard_common.auth import issue_service_token

DEFAULT_TOTAL_USERS = 500
DEFAULT_SEED = 2026
MAX_FRIENDS = 50
DOMAIN = famous_catalog.DOMAIN
PASSWORD = "TicketGuard2026"
DEMO = Path("/demo/demo.json")

# Priority emails always seeded first so login.html quick accounts, showcase hubs, and
# the 12 concert artists exist out of the box even at the default SEED_USERS=500.
PRIORITY_USERS = (
    f"checo.perez@{DOMAIN}",
    f"lionel.messi@{DOMAIN}",
    f"albert.einstein@{DOMAIN}",
    f"peter.parker@{DOMAIN}",
    # Showcase >=24h and <24h friends for Checo, Messi, Einstein & Parker
    f"max.verstappen@{DOMAIN}", f"lewis.hamilton@{DOMAIN}", f"fernando.alonso@{DOMAIN}",
    f"carlos.sainz@{DOMAIN}", f"ayrton.senna@{DOMAIN}", f"canelo.alvarez@{DOMAIN}",
    f"hugo.sanchez@{DOMAIN}", f"rafael.marquez@{DOMAIN}", f"patricio.oward@{DOMAIN}",
    f"charles.leclerc@{DOMAIN}", f"lando.norris@{DOMAIN}", f"oscar.piastri@{DOMAIN}",
    f"tony.stark@{DOMAIN}", f"bruce.wayne@{DOMAIN}", f"nikola.tesla@{DOMAIN}",
    f"cristiano.ronaldo@{DOMAIN}", f"michael.jordan@{DOMAIN}",
    f"diego.maradona@{DOMAIN}", f"ronaldinho.gaucho@{DOMAIN}", f"andres.iniesta@{DOMAIN}",
    f"xavi.hernandez@{DOMAIN}", f"luis.suarez@{DOMAIN}", f"angel.di.maria@{DOMAIN}",
    f"rafael.nadal@{DOMAIN}", f"marie.curie@{DOMAIN}", f"kylian.mbappe@{DOMAIN}",
    f"erling.haaland@{DOMAIN}", f"lamine.yamal@{DOMAIN}", f"jude.bellingham@{DOMAIN}",
    f"diana.prince@{DOMAIN}", f"isaac.newton@{DOMAIN}", f"alan.turing@{DOMAIN}",
    f"ada.lovelace@{DOMAIN}", f"richard.feynman@{DOMAIN}", f"carl.sagan@{DOMAIN}",
    f"mario.molina@{DOMAIN}", f"galileo.galilei@{DOMAIN}", f"stephen.hawking@{DOMAIN}",
    f"rosalind.franklin@{DOMAIN}", f"katherine.johnson@{DOMAIN}", f"grace.hopper@{DOMAIN}",
    f"stephen.strange@{DOMAIN}", f"miles.morales@{DOMAIN}", f"gwen.stacy@{DOMAIN}",
    f"steve.rogers@{DOMAIN}", f"natasha.romanoff@{DOMAIN}", f"matt.murdock@{DOMAIN}",
    f"clark.kent@{DOMAIN}", f"wanda.maximoff@{DOMAIN}", f"kamala.khan@{DOMAIN}",
    f"barry.allen@{DOMAIN}", f"logan.howlett@{DOMAIN}", f"usain.bolt@{DOMAIN}",
)

PRIORITY_ARTISTS = (
    f"queen@{DOMAIN}",
    f"daft.punk@{DOMAIN}",
    f"cafe.tacvba@{DOMAIN}",
    f"arctic.monkeys@{DOMAIN}",
    f"taylor.swift@{DOMAIN}",
    f"coldplay@{DOMAIN}",
    f"miles.davis@{DOMAIN}",
    f"hans.zimmer@{DOMAIN}",
    f"john.mayer@{DOMAIN}",
    f"kendrick.lamar@{DOMAIN}",
    f"bad.bunny@{DOMAIN}",
    f"metallica@{DOMAIN}",
)

# Showcase recent (< 24 h) friendship pairs so R4 '< 24 h too recent' can be tested immediately.
CURATED_RECENT_PAIRS: tuple[tuple[str, str], ...] = (
    (f"checo.perez@{DOMAIN}", f"charles.leclerc@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"lando.norris@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"oscar.piastri@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"tony.stark@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"bruce.wayne@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"nikola.tesla@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"cristiano.ronaldo@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"michael.jordan@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"kylian.mbappe@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"erling.haaland@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"lamine.yamal@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"jude.bellingham@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"diana.prince@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"nikola.tesla@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"rosalind.franklin@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"katherine.johnson@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"grace.hopper@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"stephen.strange@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"wanda.maximoff@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"kamala.khan@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"barry.allen@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"logan.howlett@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"usain.bolt@{DOMAIN}"),
)

CURATED_ELIGIBLE_PAIRS: tuple[tuple[str, str], ...] = (
    (f"checo.perez@{DOMAIN}", f"max.verstappen@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"lewis.hamilton@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"fernando.alonso@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"carlos.sainz@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"ayrton.senna@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"canelo.alvarez@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"lionel.messi@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"albert.einstein@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"peter.parker@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"hugo.sanchez@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"rafael.marquez@{DOMAIN}"),
    (f"checo.perez@{DOMAIN}", f"patricio.oward@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"diego.maradona@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"ronaldinho.gaucho@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"andres.iniesta@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"xavi.hernandez@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"luis.suarez@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"angel.di.maria@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"rafael.nadal@{DOMAIN}"),
    (f"lionel.messi@{DOMAIN}", f"marie.curie@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"marie.curie@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"isaac.newton@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"alan.turing@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"ada.lovelace@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"richard.feynman@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"carl.sagan@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"mario.molina@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"galileo.galilei@{DOMAIN}"),
    (f"albert.einstein@{DOMAIN}", f"stephen.hawking@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"miles.morales@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"gwen.stacy@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"tony.stark@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"steve.rogers@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"natasha.romanoff@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"matt.murdock@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"bruce.wayne@{DOMAIN}"),
    (f"peter.parker@{DOMAIN}", f"clark.kent@{DOMAIN}"),
)


def build_users(
    count: int,
    existing_emails: set[str],
    *,
    domain: str = DOMAIN,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    """Deterministically builds `count` extra user specs from famous_catalog (users + band/artist managers)."""
    if count <= 0:
        return []
    used = {e.strip().lower() for e in existing_emails}
    famous_users, famous_artists = famous_catalog.build_datasets(seed=seed)

    def remap_domain(entry: dict[str, Any]) -> dict[str, Any]:
        addr = entry["email"]
        if domain != DOMAIN:
            addr = f"{addr.split('@', 1)[0]}@{domain}"
        return {
            "email": addr,
            "role": entry["role"],
            "verified": True,
            "name": entry["name"],
            "phone": entry["phone"],
            "city": entry["city"],
        }

    # Build ordered pool: showcase accounts (Alice R4 hub + famous hubs + 12 concert artists),
    # then interleaved famous users from all 4 categories + remaining band/artist managers.
    ordered_pool: list[dict[str, Any]] = [
        {
            "email": f"alice@{domain}",
            "role": "user",
            "verified": True,
            "name": "Alice Dupont",
            "phone": "+33 6 10 20 30 01",
            "city": "Pau",
        },
    ]

    users_by_email = {u["email"]: u for u in famous_users}
    artists_by_email = {a["email"]: a for a in famous_artists}

    for addr in PRIORITY_USERS:
        if addr in users_by_email:
            ordered_pool.append(remap_domain(users_by_email[addr]))
    for addr in PRIORITY_ARTISTS:
        if addr in artists_by_email:
            ordered_pool.append(remap_domain(artists_by_email[addr]))

    # Interleave remaining famous users round-robin across the 4 categories (football, science, superhero, sports)
    # plus occasional remaining band/artist managers so even at count=500 all 4 categories & all 9 genres appear.
    priority_u_set = set(PRIORITY_USERS)
    priority_a_set = set(PRIORITY_ARTISTS)
    buckets: dict[str, list[dict[str, Any]]] = {"football": [], "science": [], "superhero": [], "sports": []}
    for u in famous_users:
        if u["email"] not in priority_u_set:
            buckets[u["category"]].append(remap_domain(u))
    rest_artists = [remap_domain(a) for a in famous_artists if a["email"] not in priority_a_set]

    max_len = max(len(b) for b in buckets.values())
    artist_idx = 0
    for i in range(max_len):
        for cat in ("football", "science", "superhero", "sports"):
            if i < len(buckets[cat]):
                ordered_pool.append(buckets[cat][i])
        if i % 3 == 0 and artist_idx < len(rest_artists):
            ordered_pool.append(rest_artists[artist_idx])
            artist_idx += 1
    while artist_idx < len(rest_artists):
        ordered_pool.append(rest_artists[artist_idx])
        artist_idx += 1

    users: list[dict[str, Any]] = []
    for spec in ordered_pool:
        if len(users) >= count:
            break
        addr = spec["email"].lower()
        if addr in used:
            continue
        used.add(addr)
        users.append(spec)

    # Fallback if caller asks for more than the 1,121 curated entries
    rng = random.Random(seed)
    idx = 1
    while len(users) < count:
        addr = f"fan.{idx:04d}@{domain}"
        idx += 1
        if addr in used:
            continue
        used.add(addr)
        city = rng.choice(famous_catalog.GLOBAL_CITIES)
        users.append({
            "email": addr,
            "role": "user",
            "verified": True,
            "name": f"TicketGuard Fan {idx}",
            "phone": f"+52 55 {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)}",
            "city": city,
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

    def remap(addr: str) -> str:
        return addr if domain == DOMAIN else f"{addr.split('@', 1)[0]}@{domain}"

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

    # Curated famous connections (both >=24h eligible and <24h recent pairs)
    for e1, e2 in (*CURATED_ELIGIBLE_PAIRS, *CURATED_RECENT_PAIRS):
        u1, u2 = by_email.get(remap(e1)), by_email.get(remap(e2))
        if u1 and u2 and u1 != alice_id and u2 != alice_id:
            connect(u1, u2, cap=max_friends - 1)

    hub_targets = {
        by_email.get(f"checo.perez@{domain}"): min(46, len(regular) - 1),
        by_email.get(f"lionel.messi@{domain}"): min(32, len(regular) - 1),
        by_email.get(f"albert.einstein@{domain}"): min(28, len(regular) - 1),
        by_email.get(f"peter.parker@{domain}"): min(28, len(regular) - 1),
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
            target = rng.randint(2, 4)
        elif roll < 0.16:
            target = rng.randint(15, 24)
        else:
            target = rng.randint(5, 11)
        same_city = by_city.get(u.get("city") or "", [])
        attempts = 0
        while len(adj[uid]) < target and attempts < target * 5:
            attempts += 1
            other = rng.choice(same_city) if same_city and rng.random() < 0.60 else rng.choice(all_uids)
            if other in pinned:
                continue  # keep Alice (49) & famous showcase hubs at exact curated counts
            connect(uid, other, cap=max_friends)

    pending_requests: list[tuple[str, str]] = []
    seen_pending: set[tuple[str, str]] = set()
    sent_per_sender: dict[str, int] = {}

    def add_pending(sender_id: str, recip_id: str) -> None:
        if sender_id == recip_id or recip_id in adj[sender_id] or (sender_id, recip_id) in seen_pending:
            return
        if len(adj[sender_id]) >= max_friends or sent_per_sender.get(sender_id, 0) >= 5:
            return
        pending_requests.append((sender_id, email_of[recip_id]))
        seen_pending.add((sender_id, recip_id))
        sent_per_sender[sender_id] = sent_per_sender.get(sender_id, 0) + 1

    if alice_id:
        non_friends = [u for u in all_uids if u != alice_id and u not in adj[alice_id]]
        for sender in rng.sample(non_friends, min(5, len(non_friends))):
            add_pending(sender, alice_id)

    for hub_id in hub_targets:
        if not hub_id:
            continue
        non_friends = [u for u in all_uids if u != hub_id and u != alice_id and u not in adj[hub_id]]
        for sender in rng.sample(non_friends, min(6, len(non_friends))):
            add_pending(sender, hub_id)

    for _ in range(min(20, len(regular))):
        u1, u2 = rng.sample(all_uids, 2)
        if u2 in pinned:
            continue
        add_pending(u1, u2)

    external_invitations: list[tuple[str, str]] = []
    for k in range(1, 11):
        sender = alice_id if (alice_id and k <= 3) else rng.choice(all_uids)
        if len(adj[sender]) >= max_friends or sent_per_sender.get(sender, 0) >= 5:
            continue
        external_invitations.append((sender, f"invited.{k:02d}@external.test"))
        sent_per_sender[sender] = sent_per_sender.get(sender, 0) + 1

    return {uid: sorted(friends) for uid, friends in adj.items()}, pending_requests, external_invitations


def split_recent_friends(
    adj: dict[str, list[str]],
    users: list[dict[str, Any]],
    *,
    domain: str = DOMAIN,
    seed: int = DEFAULT_SEED,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Splits symmetric adjacency lists into (>= 24 h eligible, < 24 h too recent) friend lists."""
    rng = random.Random(seed + 7)
    by_email = {u["email"]: u["user_id"] for u in users}

    def remap(addr: str) -> str:
        return addr if domain == DOMAIN else f"{addr.split('@', 1)[0]}@{domain}"

    curated_recent: set[tuple[str, str]] = set()
    for e1, e2 in CURATED_RECENT_PAIRS:
        u1, u2 = by_email.get(remap(e1)), by_email.get(remap(e2))
        if u1 and u2:
            curated_recent.add((min(u1, u2), max(u1, u2)))

    curated_eligible: set[tuple[str, str]] = set()
    for e1, e2 in CURATED_ELIGIBLE_PAIRS:
        u1, u2 = by_email.get(remap(e1)), by_email.get(remap(e2))
        if u1 and u2:
            curated_eligible.add((min(u1, u2), max(u1, u2)))

    eligible: dict[str, list[str]] = {uid: [] for uid in adj}
    recent: dict[str, list[str]] = {uid: [] for uid in adj}
    seen_pairs: set[tuple[str, str]] = set()

    for uid, friends in sorted(adj.items()):
        for fid in friends:
            pair = (min(uid, fid), max(uid, fid))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            if pair in curated_recent:
                is_recent = True
            elif pair in curated_eligible:
                is_recent = False
            else:
                is_recent = rng.random() < 0.18
            target = recent if is_recent else eligible
            target[pair[0]].append(pair[1])
            target[pair[1]].append(pair[0])

    return (
        {uid: sorted(v) for uid, v in eligible.items()},
        {uid: sorted(v) for uid, v in recent.items()},
    )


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
        eligible_adj, recent_adj = split_recent_friends(adj, users, domain=domain, seed=seed)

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

    elig_pairs = sum(len(v) for v in eligible_adj.values()) // 2
    recent_pairs = sum(len(v) for v in recent_adj.values()) // 2
    print(
        f"Seeded {len(users)} extra famous profiles (password {password}): {elig_pairs} >=24h + "
        f"{recent_pairs} <24h friendships queued for profile-demo-seed, {len(pending_requests)} pending requests, "
        f"{len(external_invitations)} external invitations (R5)."
    )
    return [
        {
            "user_id": u["user_id"],
            "name": u["name"],
            "email": u["email"],
            "role": u["role"],
            "friends": eligible_adj[u["user_id"]],
            "recent_friends": recent_adj[u["user_id"]],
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
