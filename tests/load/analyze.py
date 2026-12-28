"""Resumen de una corrida. Uso: analyze.py <carpeta> [desde_s hasta_s] (segundos desde la primera petición)."""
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
         if float(t) > 0 and n != "liberacion_s"]
marks = [r for r in rows if float(r[1]) == 0]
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


out = {"desde_s": lo, "hasta_s": round(hi, 1), "inicio_epoch": t0, "rutas": {}}
for n, v in sorted(names.items()):
    ms = [r[2] for r in v]
    out["rutas"][n] = {"n": len(v), "por_s": rate(len(v)), "p50": pct(ms, .5), "p95": pct(ms, .95),
                       "max": max(ms),
                       "codigos": dict(collections.Counter(f"{r[3]} {r[4]}".strip() for r in v))}
m2 = [r for r in names["retener"] if r[3] in (200, 201, 409)]
if m2 and "-e2-" in folder:  # M2 solo se mide en E2; las ráfagas de E1 son un dato complementario
    out["M2"] = {"objetivo_p95_ms": 600, "p95_ms": pct([r[2] for r in m2], .95), "n": len(m2), "por_s": rate(len(m2)),
                 "creadas_por_s": rate(sum(r[3] == 201 for r in m2)),
                 "rechazadas_409_por_s": rate(sum(r[3] == 409 for r in m2))}
pay = names["pagar"]
if pay:
    out["M3"] = {"objetivo_p95_ms": 3000, "p95_ms": pct([r[2] for r in pay], .95), "por_s": rate(len(pay))}
write = names["retener"] + pay
if write:
    bad = sum(r[3] >= 500 or r[3] == 0 for r in write)
    out["M16"] = {"5xx_o_sin_respuesta": bad, "n": len(write), "pct": round(100 * bad / len(write), 3)}
out["429"] = sum(r[3] == 429 for r in timed)
tally = collections.defaultdict(collections.Counter)
for n, _, _, s, c, x in marks:
    if n != "asiento_ganado":
        tally[n][f"{s} {c} {x}".strip()] += 1
out["marcas"] = {k: dict(v) for k, v in tally.items()}
won = collections.Counter(r[4] for r in marks if r[0] == "asiento_ganado")
if won:
    out["asientos_ganados"] = {"n": len(won), "con_mas_de_un_dueno": sum(v > 1 for v in won.values())}
freed = [(float(r[2]) / 1000, r[3]) for r in rows if r[0] == "liberacion_s"]
if freed:
    out["M8"] = {"n": len(freed), "p50_s": pct([f for f, _ in freed], .5), "max_s": max(freed)[0],
                 "sin_liberar": sum(s != "201" for _, s in freed)}


def at(e):
    return round(datetime.fromisoformat(e["at"]).timestamp() * 1000)


if os.path.exists(f"{folder}/admissions.jsonl"):
    with open(f"{folder}/admissions.jsonl") as f:
        sent = [json.loads(x) for x in f]
    adm = list({e["id"]: e for e in sent}.values())  # el outbox puede reenviar: un mensaje, un evento
    granted = sorted(at(e) for e in adm if e["type"] == "admission.granted")
    # A igual instante, primero el fin del pase anterior.
    steps = sorted([(t, 1) for t in granted] + [(at(e), -1) for e in adm if e["type"] != "admission.granted"])
    active = peak = j = fastest = 0
    for _, d in steps:
        active += d
        peak = max(peak, active)
    for i, t in enumerate(granted):  # ventana de 1 s que termina en t
        while granted[j] <= t - 1000:
            j += 1
        fastest = max(fastest, i - j + 1)
    out["M15"] = {"admitidos": len(granted), "max_por_s": fastest, "reenvios": len(sent) - len(adm), "max_activos": peak,
                  "por_s_en_ventana": rate(sum(lo <= t / 1000 - t0 <= hi for t in granted)),
                  "motivos": dict(collections.Counter(e["reason"] for e in adm if e["reason"]))}
if os.path.exists(f"{folder}/cpu.txt"):
    cpu = collections.defaultdict(list)
    with open(f"{folder}/cpu.txt") as f:
        for line in f:
            p = line.split()
            if len(p) == 6 and lo <= int(p[1]) - t0 <= hi:
                cpu[p[2]].append((float(p[0]), int(p[3]), int(p[4]), int(p[5])))
    out["cpu_pct_de_un_nucleo"] = {}
    for n, v in sorted(cpu.items()):
        if len(v) > 2 and v[-1][0] > v[0][0]:
            mean = (v[-1][1] - v[0][1]) / (v[-1][0] - v[0][0]) / 1e4
            out["cpu_pct_de_un_nucleo"][n.replace("ticketguard-", "")] = {
                "media": round(mean), "throttled_s": round((v[-1][2] - v[0][2]) / 1e6, 1),
                "mem_max_mb": max(x[3] for x in v) >> 20}
with open(f"{folder}/summary.json", "w") as f:
    json.dump(out, f, indent=1, ensure_ascii=False)
print(json.dumps(out, indent=1, ensure_ascii=False))
