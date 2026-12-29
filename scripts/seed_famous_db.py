"""Loads the 1,000 famous dummy user profiles and 120 famous band/artist managers into PostgreSQL.

Creates:
  1. 1,000 verified 'user' accounts in auth-db + profiles in profile-db (250 footballers,
     250 historical scientists, 250 superheroes, 250 multi-sport athletes incl. Checo Perez).
  2. 120 verified 'manager' accounts in auth-db + profiles in profile-db (famous bands & artists
     across all TicketGuard genres: rock, indie, electronic, pop, latin, jazz, classical, acoustic, other).
  3. An additional PostgreSQL database `artists` (inside profile-db container) with table
     `artist_profiles` cataloging all 120 bands/artists with their genre, city, email, and user_id.
  4. A realistic social graph (respecting R4 <= 50 friends/user) with BOTH:
       - Eligible friendships (> 24 h: dated 3 to 120 days ago)
       - Recent friendships (< 24 h: dated 1 to 18 hours ago, so R4 '< 24 h too recent' can be tested)
       - Pending incoming friend requests & R5 external invitations
     All friendships also emit `friendship.created` envelopes into profile-db.outbox so
     reservation-service syncs them automatically via RabbitMQ.

Existing core demo accounts (ana@, bruno@, manager@, etc.) are preserved untouched.

Usage:
  python3 scripts/seed_famous_db.py   (Windows: py scripts/seed_famous_db.py)
"""
from __future__ import annotations

import json
import random
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from famous_catalog import DOMAIN, export_json

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
NAMESPACE = uuid.UUID("7f3c8e2a-9a10-4b2c-8d11-1234567890ab")
MAX_FRIENDS = 50
AUTH_CONTAINER = "ticketguard-platform-auth-db-1"
PROFILE_CONTAINER = "ticketguard-platform-profile-db-1"


def _sql_str(val: str | None) -> str:
    if val is None:
        return "NULL"
    return "'" + val.replace("'", "''") + "'"


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _psql(container: str, user: str, dbname: str, sql: str) -> str:
    proc = subprocess.run(
        ["docker", "exec", "-i", container, "psql", "-v", "ON_ERROR_STOP=1", "-U", user, "-d", dbname],
        input=sql,
        encoding="utf-8",  # not the one of Windows (cp1252): some names do not fit in it
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"psql failed on {container}/{dbname}:\n{proc.stderr}\n{proc.stdout}")
    return proc.stdout


def _fetch_existing_password_hash() -> str:
    out = subprocess.check_output(
        [
            "docker", "exec", AUTH_CONTAINER,
            "psql", "-U", "auth", "-d", "auth", "-Atc",
            "SELECT password_hash FROM accounts WHERE email = 'ana@ticketguard.test' LIMIT 1;",
        ],
        text=True,
    ).strip()
    if not out or not out.startswith("$argon2"):
        raise RuntimeError(f"Could not read Argon2id password_hash from auth-db (got {out!r})")
    return out


def _ensure_artists_database() -> None:
    exists = subprocess.check_output(
        [
            "docker", "exec", PROFILE_CONTAINER,
            "psql", "-U", "profile", "-d", "postgres", "-Atc",
            "SELECT 1 FROM pg_database WHERE datname = 'artists';",
        ],
        text=True,
    ).strip()
    if exists != "1":
        _psql(PROFILE_CONTAINER, "profile", "postgres", "CREATE DATABASE artists OWNER profile;")

    schema_sql = """
    CREATE TABLE IF NOT EXISTS artist_profiles (
        artist_id uuid PRIMARY KEY,
        user_id uuid UNIQUE NOT NULL,
        name text NOT NULL,
        email text UNIQUE NOT NULL,
        genre varchar(32) NOT NULL,
        city text,
        phone text,
        role varchar(16) NOT NULL DEFAULT 'manager',
        verified boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_artist_profiles_genre ON artist_profiles (genre);
    """
    _psql(PROFILE_CONTAINER, "profile", "artists", schema_sql)


def _build_famous_graph(
    users: list[dict[str, Any]],
    now: datetime,
    seed: int = 2026,
) -> tuple[list[tuple[str, str, datetime]], list[tuple[str, str, str | None, datetime]]]:
    """Builds friendships (a_id, b_id, since) with a mix of >24h and <24h, plus pending requests.

    Returns:
      - friendships: list of (user_a_id, user_b_id, since_dt) with user_a_id < user_b_id
      - requests: list of (sender_id, recipient_email, recipient_id_or_None, created_at_dt)
    """
    rng = random.Random(seed + 42)
    by_email = {u["email"]: u for u in users}
    by_cat: dict[str, list[dict[str, Any]]] = {}
    for u in users:
        by_cat.setdefault(u["category"], []).append(u)

    adj: dict[str, set[str]] = {u["user_id"]: set() for u in users}
    edges: dict[tuple[str, str], datetime] = {}

    def add_edge(uid1: str, uid2: str, since: datetime, cap: int = MAX_FRIENDS) -> bool:
        if uid1 == uid2:
            return False
        a, b = (uid1, uid2) if uid1 < uid2 else (uid2, uid1)
        if (a, b) in edges:
            return False
        if len(adj[a]) >= cap or len(adj[b]) >= cap:
            return False
        adj[a].add(b)
        adj[b].add(a)
        edges[(a, b)] = since
        return True

    def old_since() -> datetime:
        return now - timedelta(days=rng.randint(3, 120), hours=rng.randint(0, 23))

    def recent_since() -> datetime:
        return now - timedelta(hours=rng.randint(1, 18), minutes=rng.randint(5, 55))

    # 1) Curated showcase hubs with clear >24h AND <24h friends for live PoC testing
    showcase_specs: list[tuple[str, list[str], list[str], int]] = [
        (
            f"checo.perez@{DOMAIN}",
            # Guaranteed > 24h eligible friends
            [
                f"max.verstappen@{DOMAIN}", f"lewis.hamilton@{DOMAIN}", f"fernando.alonso@{DOMAIN}",
                f"carlos.sainz@{DOMAIN}", f"ayrton.senna@{DOMAIN}", f"canelo.alvarez@{DOMAIN}",
                f"lionel.messi@{DOMAIN}", f"albert.einstein@{DOMAIN}", f"peter.parker@{DOMAIN}",
                f"hugo.sanchez@{DOMAIN}", f"rafael.marquez@{DOMAIN}", f"patricio.oward@{DOMAIN}",
            ],
            # Guaranteed < 24h too recent friends (for testing R4 rejection!)
            [
                f"charles.leclerc@{DOMAIN}", f"lando.norris@{DOMAIN}", f"oscar.piastri@{DOMAIN}",
                f"tony.stark@{DOMAIN}", f"bruce.wayne@{DOMAIN}", f"nikola.tesla@{DOMAIN}",
                f"cristiano.ronaldo@{DOMAIN}", f"michael.jordan@{DOMAIN}",
            ],
            46,  # total friends target (close to R4 50 limit!)
        ),
        (
            f"lionel.messi@{DOMAIN}",
            [
                f"diego.maradona@{DOMAIN}", f"ronaldinho.gaucho@{DOMAIN}", f"andres.iniesta@{DOMAIN}",
                f"xavi.hernandez@{DOMAIN}", f"luis.suarez@{DOMAIN}", f"angel.di.maria@{DOMAIN}",
                f"checo.perez@{DOMAIN}", f"rafael.nadal@{DOMAIN}", f"marie.curie@{DOMAIN}",
            ],
            [
                f"kylian.mbappe@{DOMAIN}", f"erling.haaland@{DOMAIN}", f"lamine.yamal@{DOMAIN}",
                f"jude.bellingham@{DOMAIN}", f"diana.prince@{DOMAIN}",
            ],
            32,
        ),
        (
            f"albert.einstein@{DOMAIN}",
            [
                f"marie.curie@{DOMAIN}", f"isaac.newton@{DOMAIN}", f"alan.turing@{DOMAIN}",
                f"ada.lovelace@{DOMAIN}", f"richard.feynman@{DOMAIN}", f"carl.sagan@{DOMAIN}",
                f"mario.molina@{DOMAIN}", f"galileo.galilei@{DOMAIN}", f"stephen.hawking@{DOMAIN}",
            ],
            [
                f"nikola.tesla@{DOMAIN}", f"rosalind.franklin@{DOMAIN}", f"katherine.johnson@{DOMAIN}",
                f"grace.hopper@{DOMAIN}", f"stephen.strange@{DOMAIN}",
            ],
            28,
        ),
        (
            f"peter.parker@{DOMAIN}",
            [
                f"miles.morales@{DOMAIN}", f"gwen.stacy@{DOMAIN}", f"tony.stark@{DOMAIN}",
                f"steve.rogers@{DOMAIN}", f"natasha.romanoff@{DOMAIN}", f"matt.murdock@{DOMAIN}",
                f"bruce.wayne@{DOMAIN}", f"clark.kent@{DOMAIN}", f"checo.perez@{DOMAIN}",
            ],
            [
                f"wanda.maximoff@{DOMAIN}", f"kamala.khan@{DOMAIN}", f"barry.allen@{DOMAIN}",
                f"logan.howlett@{DOMAIN}", f"usain.bolt@{DOMAIN}",
            ],
            28,
        ),
    ]

    pinned_ids: set[str] = set()
    all_ids = [u["user_id"] for u in users]

    for hub_email, old_list, recent_list, target in showcase_specs:
        hub = by_email.get(hub_email)
        if not hub:
            continue
        hid = hub["user_id"]
        pinned_ids.add(hid)
        for addr in old_list:
            other = by_email.get(addr)
            if other:
                add_edge(hid, other["user_id"], old_since(), cap=MAX_FRIENDS - 1)
        for addr in recent_list:
            other = by_email.get(addr)
            if other:
                add_edge(hid, other["user_id"], recent_since(), cap=MAX_FRIENDS - 1)
        # Fill remaining showcase friends up to target (~85% >24h, ~15% <24h)
        pool = [uid for uid in all_ids if uid != hid and uid not in adj[hid]]
        rng.shuffle(pool)
        for cand in pool:
            if len(adj[hid]) >= target:
                break
            since = old_since() if rng.random() < 0.85 else recent_since()
            add_edge(hid, cand, since, cap=MAX_FRIENDS - 1)

    # 2) Populate social graph for all 1,000 famous users (~80% >24h, ~20% <24h)
    for u in users:
        uid = u["user_id"]
        if uid in pinned_ids:
            continue
        roll = rng.random()
        if roll < 0.10:
            target = rng.randint(3, 5)
        elif roll < 0.25:
            target = rng.randint(14, 22)
        else:
            target = rng.randint(6, 13)
        same_cat = [x["user_id"] for x in by_cat[u["category"]] if x["user_id"] != uid]
        attempts = 0
        while len(adj[uid]) < target and attempts < target * 6:
            attempts += 1
            other_id = rng.choice(same_cat) if rng.random() < 0.65 else rng.choice(all_ids)
            if other_id in pinned_ids:
                continue  # keep showcase hubs at their exact curated counts
            since = old_since() if rng.random() < 0.80 else recent_since()
            add_edge(uid, other_id, since, cap=MAX_FRIENDS)

    # 3) Pending incoming friend requests (so showcase accounts have live requests to accept!)
    requests: list[tuple[str, str, str | None, datetime]] = []
    seen_req: set[tuple[str, str]] = set()

    def add_req(sender_id: str, rec_email: str, rec_id: str | None) -> None:
        if rec_id and (sender_id == rec_id or rec_id in adj[sender_id]):
            return
        if (sender_id, rec_email) in seen_req:
            return
        seen_req.add((sender_id, rec_email))
        created = now - timedelta(hours=rng.randint(1, 72))
        requests.append((sender_id, rec_email, rec_id, created))

    # Give each showcase hub 5-6 recognizable incoming pending requests
    for hub_email, _, _, _ in showcase_specs:
        hub = by_email.get(hub_email)
        if not hub:
            continue
        hid = hub["user_id"]
        non_friends = [u for u in users if u["user_id"] != hid and u["user_id"] not in adj[hid]]
        for sender in rng.sample(non_friends, min(6, len(non_friends))):
            add_req(sender["user_id"], hub["email"], hid)

    # Plus 120 random pending requests across the 1,000 famous users
    for _ in range(120):
        s, r = rng.sample(users, 2)
        if len(adj[s["user_id"]]) < MAX_FRIENDS and len(adj[r["user_id"]]) < MAX_FRIENDS:
            add_req(s["user_id"], r["email"], r["user_id"])

    # Plus 20 external R5 invitations (non-registered emails)
    external_invitees = [
        "pelota.de.oro@external.test", "nobel.prize@external.test", "avengers.hq@external.test",
        "f1.paddock@external.test", "olympic.club@external.test", "nasa.mission@external.test",
        "gotham.city@external.test", "champions.vip@external.test", "cern.lab@external.test",
        "wimbledon.court@external.test", "monaco.gp@external.test", "metropolis.daily@external.test",
        "wakanda.tech@external.test", "grand.slam@external.test", "world.cup@external.test",
        "quantum.physics@external.test", "maranello.team@external.test", "silverstone.vip@external.test",
        "justice.watch@external.test", "space.explorer@external.test",
    ]
    checo_id = by_email[f"checo.perez@{DOMAIN}"]["user_id"]
    for idx, ext_email in enumerate(external_invitees):
        sender_id = checo_id if idx < 4 else rng.choice(all_ids)
        add_req(sender_id, ext_email, None)

    friendships = [(a, b, since) for (a, b), since in sorted(edges.items())]
    return friendships, requests


def main() -> None:
    users_path, artists_path = export_json(DATA_DIR)
    users: list[dict[str, Any]] = json.loads(users_path.read_text(encoding="utf-8"))
    artists: list[dict[str, Any]] = json.loads(artists_path.read_text(encoding="utf-8"))

    for item in (*users, *artists):
        item["user_id"] = str(uuid.uuid5(NAMESPACE, item["email"]))

    now = datetime.now(timezone.utc).replace(microsecond=0)
    pw_hash = _fetch_existing_password_hash()

    # 1) Insert all 1,000 users + 120 artist managers into auth-db
    auth_lines = ["BEGIN;"]
    for item in (*users, *artists):
        auth_lines.append(
            "INSERT INTO accounts (id, email, password_hash, role, verified_at, created_at, password_changed_at) "
            f"VALUES ({_sql_str(item['user_id'])}, {_sql_str(item['email'])}, {_sql_str(pw_hash)}, "
            f"{_sql_str(item['role'])}, now() - interval '60 days', now() - interval '60 days', now() - interval '60 days') "
            "ON CONFLICT (email) DO NOTHING;"
        )
    auth_lines.append("COMMIT;")
    _psql(AUTH_CONTAINER, "auth", "auth", "\n".join(auth_lines))

    # Re-read actual UUIDs from auth-db in case any email already existed
    emails_in = ", ".join(_sql_str(item["email"]) for item in (*users, *artists))
    id_rows = _psql(
        AUTH_CONTAINER, "auth", "auth",
        f"SELECT email, id FROM accounts WHERE email IN ({emails_in});",
    )
    actual_ids: dict[str, str] = {}
    for line in id_rows.splitlines():
        if "|" in line:
            parts = [p.strip() for p in line.split("|")]
            if len(parts) == 2 and "@" in parts[0]:
                actual_ids[parts[0]] = parts[1]
    for item in (*users, *artists):
        if item["email"] in actual_ids:
            item["user_id"] = actual_ids[item["email"]]

    # 2) Insert all 1,000 users + 120 artist managers into profile-db
    prof_lines = ["BEGIN;"]
    for item in (*users, *artists):
        prof_lines.append(
            "INSERT INTO profiles (user_id, email, name, phone, city, created_at, updated_at) "
            f"VALUES ({_sql_str(item['user_id'])}, {_sql_str(item['email'])}, {_sql_str(item['name'])}, "
            f"{_sql_str(item['phone'])}, {_sql_str(item['city'])}, now() - interval '60 days', now() - interval '60 days') "
            "ON CONFLICT (email) DO UPDATE SET name = EXCLUDED.name, phone = EXCLUDED.phone, city = EXCLUDED.city;"
        )
    prof_lines.append("COMMIT;")
    _psql(PROFILE_CONTAINER, "profile", "profile", "\n".join(prof_lines))

    # 3) Build & insert friendships (>24h and <24h), outbox events, and pending friend requests
    friendships, requests = _build_famous_graph(users, now)

    old_count = sum(1 for _, _, s in friendships if (now - s) >= timedelta(hours=24))
    recent_count = len(friendships) - old_count

    graph_lines = ["BEGIN;"]
    for a, b, since in friendships:
        fid = str(uuid.uuid5(NAMESPACE, f"friendship:{a}:{b}"))
        eid = str(uuid.uuid5(NAMESPACE, f"outbox:friendship.created:{a}:{b}"))
        corr = str(uuid.uuid5(NAMESPACE, f"corr:{a}:{b}"))
        since_iso = _iso_z(since)
        envelope = json.dumps({
            "event_id": eid,
            "type": "friendship.created",
            "schema_version": 1,
            "occurred_at": _iso_z(now),
            "producer": "profile-service",
            "correlation_id": corr,
            "data": {"user_id": a, "friend_id": b, "since": since_iso},
        })
        graph_lines.append(
            "WITH ins AS ("
            "  INSERT INTO friendships (friendship_id, user_a_id, user_b_id, since) "
            f" VALUES ({_sql_str(fid)}, {_sql_str(a)}, {_sql_str(b)}, {_sql_str(since_iso)}::timestamptz) "
            "  ON CONFLICT (user_a_id, user_b_id) DO NOTHING RETURNING friendship_id"
            ") "
            "INSERT INTO outbox (event_id, type, envelope) "
            f"SELECT {_sql_str(eid)}::uuid, 'friendship.created', {_sql_str(envelope)}::jsonb "
            "FROM ins ON CONFLICT (event_id) DO NOTHING;"
        )

    for sender_id, rec_email, rec_id, created in requests:
        rid = str(uuid.uuid5(NAMESPACE, f"req:{sender_id}:{rec_email}"))
        expires = created + timedelta(days=7)
        graph_lines.append(
            "INSERT INTO friend_requests (request_id, sender_id, recipient_email, recipient_id, status, expires_at, created_at) "
            f"VALUES ({_sql_str(rid)}, {_sql_str(sender_id)}, {_sql_str(rec_email)}, {_sql_str(rec_id)}, "
            f"'pending', {_sql_str(_iso_z(expires))}::timestamptz, {_sql_str(_iso_z(created))}::timestamptz) "
            "ON CONFLICT (request_id) DO NOTHING;"
        )
    graph_lines.append("COMMIT;")
    _psql(PROFILE_CONTAINER, "profile", "profile", "\n".join(graph_lines))

    # 4) Create & populate the additional PostgreSQL database `artists`
    _ensure_artists_database()
    art_lines = ["BEGIN;"]
    for a_item in artists:
        aid = str(uuid.uuid5(NAMESPACE, f"artist:{a_item['email']}"))
        art_lines.append(
            "INSERT INTO artist_profiles (artist_id, user_id, name, email, genre, city, phone, role, verified) "
            f"VALUES ({_sql_str(aid)}, {_sql_str(a_item['user_id'])}, {_sql_str(a_item['name'])}, "
            f"{_sql_str(a_item['email'])}, {_sql_str(a_item['genre'])}, {_sql_str(a_item['city'])}, "
            f"{_sql_str(a_item['phone'])}, 'manager', true) "
            "ON CONFLICT (email) DO UPDATE SET name = EXCLUDED.name, genre = EXCLUDED.genre, "
            "city = EXCLUDED.city, phone = EXCLUDED.phone;"
        )
    art_lines.append("COMMIT;")
    _psql(PROFILE_CONTAINER, "profile", "artists", "\n".join(art_lines))

    print(
        f"Loaded 1,000 famous users + 120 artist managers into auth-db, profile-db, and artists DB.\n"
        f"Friendships generated: {len(friendships)} total ({old_count} >= 24h eligible, {recent_count} < 24h too recent).\n"
        f"Pending requests & R5 invitations generated: {len(requests)}."
    )


if __name__ == "__main__":
    main()
