"""Tabla de las mediciones finales de la Fase 5. Uso: aggregate.py [desde] (carpeta inicial, por defecto 20261203-103100).

Agrupa results/<fecha>-<nombre>[-<repetición>] por nombre y da mediana [mín.–máx.] de cada indicador.
Los reinicios son la diferencia de RestartCount con la corrida anterior (restarts.txt es acumulado).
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
    return s["rutas"].get(n, {}).get(k)


def codes(s, n, pred):
    return sum(v for c, v in s["rutas"].get(n, {}).get("codigos", {}).items() if pred(c))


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
        "M2_p95": s.get("M2", {}).get("p95_ms"), "M2_por_s": s.get("M2", {}).get("por_s"),
        "creadas_por_s": s.get("M2", {}).get("creadas_por_s"),
        "retener_p95": route(s, "retener", "p95"), "retener_por_s": route(s, "retener", "por_s"),
        "unirse_p95": route(s, "unirse", "p95"), "sondeo_p95": route(s, "sondeo", "p95"),
        "sondeo_por_s": route(s, "sondeo", "por_s"),
        "sondeo_404": codes(s, "sondeo", lambda c: c == "404"),
        "M3_p95": s.get("M3", {}).get("p95_ms"), "pagar_por_s": s.get("M3", {}).get("por_s"),
        "M16_pct": s.get("M16", {}).get("pct"),
        "M15_max_por_s": s.get("M15", {}).get("max_por_s"), "M15_max_activos": s.get("M15", {}).get("max_activos"),
        "M8_max_s": s.get("M8", {}).get("max_s"),
        "vendidos": st.get("SOLD", 0), "retenidos": st.get("HELD", 0), "tickets": st.get("tickets", 0),
        "invariantes": len(read(d, "invariants.txt").splitlines()), "reinicios": restarts, "429": s.get("429"),
        "dueno_doble": s.get("asientos_ganados", {}).get("con_mas_de_un_dueno"),
        "201": codes(s, "retener", lambda c: c == "201"),
    }
    full = s["rutas"].get("unirse", {}).get("codigos", {}).get("503 queue_full")
    if full:
        m["fila_llena"] = full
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
