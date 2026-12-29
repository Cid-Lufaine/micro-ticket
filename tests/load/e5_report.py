"""Table of E5 by phase. Usage: e5_report.py <folder> (requests-*.csv and phases.txt: "<epoch> <name>")."""
import collections
import csv
import glob
import json
import sys

folder = sys.argv[1]
with open(f"{folder}/phases.txt") as f:
    phases = [(float(t), name.strip()) for t, name in (line.split(" ", 1) for line in f)]
rows, purchases = collections.defaultdict(list), collections.Counter()
for path in glob.glob(f"{folder}/requests-*.csv"):
    with open(path, newline="") as f:
        for name, at, ms, status, code, extra in csv.reader(f):
            if name == "purchase":
                purchases[code or status] += 1
            elif phases[0][0] <= float(at) < phases[-1][0]:
                phase = max(i for i, (t, _) in enumerate(phases) if t <= float(at))
                rows[phase].append((name, float(ms), int(status), code, extra))
out, bad_total = [], 0
print("| Phase | Seconds | Requests | 5xx or no answer | p50 ms | p95 ms | `city_name` in the answer |\n|---|---|---|---|---|---|---|")
for i, (start, name) in enumerate(phases[:-1]):
    r = rows[i]
    ms = sorted(x[1] for x in r)
    bad = [x for x in r if x[2] >= 500 or x[2] == 0]
    seen = collections.Counter(x[4] for x in r if x[4])
    city = ", ".join(f"{'yes' if k == 'city_name' else 'no'} {n}" for k, n in sorted(seen.items()))
    bad_total += len(bad)
    print(f"| {name} | {phases[i + 1][0] - start:.0f} | {len(r)} | {len(bad)} | {ms[len(ms) // 2]:.0f} | "
          f"{ms[int(len(ms) * .95)]:.0f} | {city} |")
    out.append({"phase": name, "requests": len(r), "bad": collections.Counter(f"{x[0]} {x[2]} {x[3]}" for x in bad),
                "p95_ms": ms[int(len(ms) * .95)]})
print("\nPurchases:", dict(purchases))
print("Failures:", {o["phase"]: dict(o["bad"]) for o in out if o["bad"]} or "none")
with open(f"{folder}/summary.json", "w") as f:
    json.dump({"phases": out, "purchases": purchases}, f, indent=1)
sys.exit(1 if bad_total or purchases["HOLD_LOST"] else 0)
