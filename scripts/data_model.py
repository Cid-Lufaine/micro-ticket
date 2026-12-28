"""Writes docs/data-model.md (Mermaid ER diagrams) from the JSON schema dumps made by scripts/data-model.sh.

Usage: python scripts/data_model.py <dump folder> <output file>
"""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

SERVICES = [
    ("catalog", "catalog-service", "catalog-db", "Cities, venues with their seat layout, events and their prices."),
    ("profile", "profile-service", "profile-db", "Personal data, friendships and friend requests (R4, R5)."),
    ("auth", "auth-service", "auth-db", "Accounts, refresh tokens, password resets and signing keys."),
    ("reservation", "reservation-service", "reservation-db (event stack)",
     "Seats, holds, orders and tickets: the allocation invariants I1–I5 live here."),
    ("payment", "payment-service", "payment-db", "Charges and refunds, idempotent by key."),
]
SKIP = {"alembic_version"}
MESSAGING = {"outbox", "processed_messages"}
SHORT = [  # Mermaid attribute types cannot contain spaces or parentheses
    (r"^timestamp(\(\d+\))? with time zone$", "timestamptz"),
    (r"^timestamp(\(\d+\))? without time zone$", "timestamp"),
    (r"^character varying(\((\d+)\))?$", r"varchar\2"),
    (r"^character(\((\d+)\))?$", r"char\2"),
    (r"^double precision$", "float8"),
    (r"^numeric\((\d+),(\d+)\)$", r"numeric_\1_\2"),
]


def short(type_: str) -> str:
    for pattern, repl in SHORT:
        type_ = re.sub(pattern, repl, type_)
    return re.sub(r"[^A-Za-z0-9_\[\]]", "_", type_).replace("[]", "_array")


def diagram(dump: dict) -> tuple[str, list[str]]:
    columns = defaultdict(list)
    for col in dump["columns"] or []:
        if col["t"] not in SKIP:
            columns[col["t"]].append(col)
    keys = defaultdict(set)  # (table, column) -> {"PK", "FK", "UK"}
    relations, uniques = [], []
    for k in dump["constraints"] or []:
        if k["t"] in SKIP:
            continue
        label = {"p": "PK", "f": "FK", "u": "UK"}[k["kind"]]
        for c in k["cols"]:
            keys[(k["t"], c)].add(label)
        if k["kind"] == "f":
            relations.append((k["t"], k["ref"], ", ".join(k["cols"])))
        if k["kind"] == "u" and len(k["cols"]) > 1:
            uniques.append(f"`{k['t']}`: ({', '.join(k['cols'])})")
    lines = ["```mermaid", "erDiagram"]
    for table in sorted(columns, key=lambda t: (t in MESSAGING, t)):
        lines.append(f"    {table} {{")
        for col in columns[table]:
            flags = ",".join(sorted(keys[(table, col["c"])], key=["PK", "FK", "UK"].index))
            note = ' "nullable"' if col["null"] else ""
            lines.append(f"        {short(col['type'])} {col['c']}{' ' + flags if flags else ''}{note}")
        lines.append("    }")
    for child, parent, cols in sorted(set(relations)):
        lines.append(f'    {parent} ||--o{{ {child} : "{cols}"')
    lines.append("```")
    return "\n".join(lines), uniques


def main(folder: str, output: str) -> None:
    parts = [
        "# Data model",
        "",
        "Generated from the running databases by `bash scripts/data-model.sh`: do not edit by hand; run it again",
        "after adding a migration. Each service owns its database (ADR-05): there are no foreign keys between",
        "services, only identifiers carried by messages (for example `event_id`, `user_id`).",
        "",
        "To browse the contents: `db-viewer.cmd` (Windows) or `bash deploy/dev-tools/up.sh` (development only).",
        "",
        "Every relational service also has `outbox` (messages waiting to be published, written in the same",
        "transaction as the change) and, if it consumes messages, `processed_messages` (deduplication).",
        "",
    ]
    for db, service, store, summary in SERVICES:
        dump = json.loads(Path(folder, f"{db}.json").read_text(encoding="utf-8"))
        text, uniques = diagram(dump)
        parts += [f"## {service}", "", f"Store: `{store}`. {summary}", "", text, ""]
        if uniques:
            parts += ["Composite unique constraints: " + "; ".join(uniques) + ".", ""]
    parts += [REDIS]
    Path(output).write_text("\n".join(parts), encoding="utf-8", newline="\n")


REDIS = """## Redis stores

Not relational, so not generated: kept by hand from the code.

**redis-queue** (queue-service, AOF persistence). `{e}` is an event id, `{u}` a user id.

| Key | Type | Content |
|---|---|---|
| `q:events` | set | Events with an open queue (the admission worker walks it) |
| `q:{e}:meta` | hash | Capacity, entry limit (3× capacity, R8), sale opening, sale status, admission rate and tokens |
| `q:{e}:waiting` | sorted set | Users waiting, scored by arrival sequence (position = rank) |
| `q:{e}:entry:{u}` | hash | The user's entry: id, status, pass, joined/ended time and reason |
| `q:{e}:admitted` | set | Users holding an admission pass |
| `q:{e}:inactive` | sorted set | Admitted users by inactivity deadline (D4b) |
| `q:{e}:recent` | sorted set | Passes ended in the last second (admission rate) |
| `q:{e}:buyers`, `q:{e}:tickets` | set, hash | Users who bought; holder of each ticket (friends shown in the queue) |
| `q:friends:{u}` | sorted set | Friends of a user, scored by friendship date (R4: 24 h rule) |
| `q:outbox` | stream | Messages to publish, written by the same Lua script as the change |
| `q:admission:lock` | string | Lock so only one worker admits at a time |

**redis-cache** (catalog-service, no persistence, LRU). Read view of availability, rebuilt from messages.

| Key | Type | Content |
|---|---|---|
| `availability:{e}` | hash | One field per zone: JSON with available, held, sold, version and `as_of`; only newer versions replace it |
| `availability-seats:{e}` | hash | One field per zone: JSON with the held and sold seats and `as_of`, for the public seat map |
"""

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
