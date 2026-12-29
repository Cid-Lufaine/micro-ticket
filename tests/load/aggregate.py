"""Table of the final measurements of Phase 5. Usage: aggregate.py [from] (first folder, 20261203-103100 by default).

Groups results/<date>-<name>[-<repetition>] by name and gives the median [min–max] of each indicator.
The restarts are the difference of RestartCount with the previous run (restarts.txt is cumulative).
"""
import json
import os
import re
import statistics
import sys
from collections import defaultdict

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
start = sys.argv[1] if len(sys.argv) > 1 else "20261203-103100"
runs = sorted(d for d in os.listdir(ROOT) if re.match(r"\d{8}-\d{6}-", d) and d >= start)


def read(d, f):
    p = os.path.join(ROOT, d, f)
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def route(s, n, k):
    return s["routes"].get(n, {}).get(k)


def codes(s, n, pred):
    return sum(v for c, v in s["routes"].get(n, {}).get("codes", {}).items() if pred(c))


def seats(d):
    out = {}
    for line in read(d, "seats.txt").split():
        k, _, v = line.partition("|")
        out[k] = int(v)
    return out


prev = {}
rows = defaultdict(list)
for d in runs:
    if not os.path.exists(os.path.join(ROOT, d, "summary.json")):
        continue
    s = json.load(open(os.path.join(ROOT, d, "summary.json"), encoding="utf-8"))
    cur = {}
    for line in read(d, "restarts.txt").splitlines():
        n, name = line.split()
        cur[name] = int(n)
    restarts = sum(max(0, v - prev.get(k, 0)) for k, v in cur.items())
    prev = cur
    name = re.sub(r"^\d{8}-\d{6}-", "", d)
    name = re.sub(r"-\d+$", "", name) if name.startswith("e1") else name
    st = seats(d)
    m = {
        "M2_p95": s.get("M2", {}).get("p95_ms"), "M2_per_s": s.get("M2", {}).get("per_s"),
        "created_per_s": s.get("M2", {}).get("created_per_s"),
        "hold_p95": route(s, "hold", "p95"), "hold_per_s": route(s, "hold", "per_s"),
        "join_p95": route(s, "join", "p95"), "poll_p95": route(s, "poll", "p95"),
        "poll_per_s": route(s, "poll", "per_s"),
        "poll_404": codes(s, "poll", lambda c: c == "404"),
        "M3_p95": s.get("M3", {}).get("p95_ms"), "pay_per_s": s.get("M3", {}).get("per_s"),
        "M1_p95": s.get("M1", {}).get("p95_ms"), "M1_per_s": s.get("M1", {}).get("per_s"),
        "M4_pct": s.get("M4", {}).get("pct"), "M7_p99_s": s.get("M7", {}).get("p99_s"),
        "M16_pct": s.get("M16", {}).get("pct"),
        "M15_max_per_s": s.get("M15", {}).get("max_per_s"), "M15_max_active": s.get("M15", {}).get("max_active"),
        "M8_max_s": s.get("M8", {}).get("max_s"),
        "sold": st.get("SOLD", 0), "held": st.get("HELD", 0), "tickets": st.get("tickets", 0),
        "invariants": len(read(d, "invariants.txt").splitlines()), "restarts": restarts, "429": s.get("429"),
        "two_owners": s.get("seats_won", {}).get("with_two_owners"),
        "201": codes(s, "hold", lambda c: c == "201"),
    }
    full = s["routes"].get("join", {}).get("codes", {}).get("503 queue_full")
    if full:
        m["queue_full"] = full
    rows[name].append((d, m))


def fmt(v):
    v = [x for x in v if x is not None]
    if not v:
        return "—"
    med = statistics.median(v)
    r = (lambda x: f"{x:g}") if all(isinstance(x, int) for x in v) else (lambda x: f"{x:.1f}")
    return r(med) if min(v) == max(v) else f"{r(med)} [{r(min(v))}–{r(max(v))}]"


for name in sorted(rows):
    reps = rows[name]
    print(f"\n## {name}  (n={len(reps)}: {', '.join(d[:15] for d, _ in reps)})")
    keys = [k for k in reps[0][1] if any(m.get(k) not in (None, 0) for _, m in reps)]
    for k in keys:
        print(f"  {k:16} {fmt([m.get(k) for _, m in reps])}")
