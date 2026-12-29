"""Summary of a run. Usage: analyze.py <folder> [from_s to_s] (seconds since the first request)."""
import collections
import csv
import glob
import json
import os
import sys
from datetime import datetime

folder = sys.argv[1]
lo, hi = (float(x) for x in sys.argv[2:4]) if len(sys.argv) > 3 else (0, 1e9)
rows = []
for path in glob.glob(f"{folder}/requests-*.csv"):
    with open(path, newline="") as f:
        rows += [r for r in csv.reader(f) if len(r) == 6]
timed = [(n, float(t), float(ms), int(s), c, x) for n, t, ms, s, c, x in rows
         if float(t) > 0 and n != "release_s"]
ages = [(float(ms) / 1000, s, x) for n, _, ms, s, _, x in rows if n == "age_s"]
marks = [r for r in rows if float(r[1]) == 0 and r[0] != "age_s"]
t0 = min(r[1] for r in timed)
hi = min(hi, max(r[1] for r in timed) - t0)
span = max(hi - lo, 0.001)
names = collections.defaultdict(list)
for r in timed:
    if lo <= r[1] - t0 <= hi:
        names[r[0]].append(r)


def pct(v, q):
    v = sorted(v)
    return round(v[min(len(v) - 1, int(len(v) * q))], 1) if v else None


def rate(n):
    return round(n / span, 1)


out = {"from_s": lo, "to_s": round(hi, 1), "start_epoch": t0, "routes": {}}
for n, v in sorted(names.items()):
    ms = [r[2] for r in v]
    out["routes"][n] = {"n": len(v), "per_s": rate(len(v)), "p50": pct(ms, .5), "p95": pct(ms, .95),
                       "max": max(ms),
                       "codes": dict(collections.Counter(f"{r[3]} {r[4]}".strip() for r in v))}
m2 = [r for r in names["hold"] if r[3] in (200, 201, 409)]
if m2 and "-e2-" in folder:  # M2 is measured only in E2; the bursts of E1 are extra data
    out["M2"] = {"goal_p95_ms": 600, "p95_ms": pct([r[2] for r in m2], .95), "n": len(m2), "per_s": rate(len(m2)),
                 "created_per_s": rate(sum(r[3] == 201 for r in m2)),
                 "refused_409_per_s": rate(sum(r[3] == 409 for r in m2))}
pay = names["pay"]
if pay:
    out["M3"] = {"goal_p95_ms": 3000, "p95_ms": pct([r[2] for r in pay], .95), "per_s": rate(len(pay))}
write = names["hold"] + pay
if write:
    bad = sum(r[3] >= 500 or r[3] == 0 for r in write)
    out["M16"] = {"5xx_or_no_answer": bad, "n": len(write), "pct": round(100 * bad / len(write), 3)}
look = names["availability"]
if look:
    bad = sum(r[3] >= 500 or r[3] == 0 for r in look)
    out["M1"] = {"goal_p95_ms": 250, "p95_ms": pct([r[2] for r in look], .95), "per_s": rate(len(look))}
    out["M4"] = {"goal_pct": 0.5, "5xx_or_no_answer": bad, "pct": round(100 * bad / len(look), 3)}
if ages:
    seconds = [a for a, _, _ in ages]
    out["M7"] = {"goal_p99_s": 5, "p99_s": pct(seconds, .99), "p50_s": pct(seconds, .5), "max_s": round(max(seconds), 2),
                 "n": len(ages), "never_seen": sum(s != "200" for _, s, _ in ages)}
out["429"] = sum(r[3] == 429 for r in timed)
tally = collections.defaultdict(collections.Counter)
for n, _, _, s, c, x in marks:
    if n != "seat_won":
        tally[n][f"{s} {c} {x}".strip()] += 1
out["marks"] = {k: dict(v) for k, v in tally.items()}
won = collections.Counter(r[4] for r in marks if r[0] == "seat_won")
if won:
    out["seats_won"] = {"n": len(won), "with_two_owners": sum(v > 1 for v in won.values())}
freed = [(float(r[2]) / 1000, r[3]) for r in rows if r[0] == "release_s"]
if freed:
    out["M8"] = {"n": len(freed), "p50_s": pct([f for f, _ in freed], .5), "max_s": max(freed)[0],
                 "not_freed": sum(s != "201" for _, s in freed)}


def at(e):
    return round(datetime.fromisoformat(e["at"]).timestamp() * 1000)


if os.path.exists(f"{folder}/admissions.jsonl"):
    with open(f"{folder}/admissions.jsonl") as f:
        sent = [json.loads(x) for x in f]
    adm = list({e["id"]: e for e in sent}.values())  # the outbox may resend: one message, one event
    granted = sorted(at(e) for e in adm if e["type"] == "admission.granted")
    # At the same instant, the end of the previous pass first.
    steps = sorted([(t, 1) for t in granted] + [(at(e), -1) for e in adm if e["type"] != "admission.granted"])
    active = peak = j = fastest = 0
    for _, d in steps:
        active += d
        peak = max(peak, active)
    for i, t in enumerate(granted):  # 1 s window that ends at t
        while granted[j] <= t - 1000:
            j += 1
        fastest = max(fastest, i - j + 1)
    out["M15"] = {"admitted": len(granted), "max_per_s": fastest, "resent": len(sent) - len(adm), "max_active": peak,
                  "per_s_in_window": rate(sum(lo <= t / 1000 - t0 <= hi for t in granted)),
                  "reasons": dict(collections.Counter(e["reason"] for e in adm if e["reason"]))}
if os.path.exists(f"{folder}/cpu.txt"):
    cpu = collections.defaultdict(list)
    with open(f"{folder}/cpu.txt") as f:
        for line in f:
            p = line.split()
            if len(p) == 6 and lo <= int(p[1]) - t0 <= hi:
                cpu[p[2]].append((float(p[0]), int(p[3]), int(p[4]), int(p[5])))
    out["cpu_pct_of_a_core"] = {}
    for n, v in sorted(cpu.items()):
        if len(v) > 2 and v[-1][0] > v[0][0]:
            mean = (v[-1][1] - v[0][1]) / (v[-1][0] - v[0][0]) / 1e4
            out["cpu_pct_of_a_core"][n.replace("ticketguard-", "")] = {
                "mean": round(mean), "throttled_s": round((v[-1][2] - v[0][2]) / 1e6, 1),
                "mem_max_mb": max(x[3] for x in v) >> 20}
with open(f"{folder}/summary.json", "w") as f:
    json.dump(out, f, indent=1, ensure_ascii=False)
print(json.dumps(out, indent=1, ensure_ascii=False))
