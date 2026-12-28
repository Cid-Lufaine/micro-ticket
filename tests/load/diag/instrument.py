"""Mide dónde se va el tiempo de POST /v1/holds sin cambiar el servicio (override.yaml lo monta).

Escribe en /tmp/diag.jsonl una línea por petición: total en la aplicación, espera del pool, tiempo de
cada sentencia (visto por la corrutina: incluye su espera en el bucle de eventos), commit y cuántas
peticiones había en curso.
"""
import asyncio
import contextvars
import json
import time

import sqlalchemy.pool
from sqlalchemy import event

from app import main

current = contextvars.ContextVar("diag", default=None)
out = open("/tmp/diag.jsonl", "a", buffering=1)
clock = time.perf_counter


def label(sql: str) -> str:
    words = sql.replace('"', "").split()
    table = next((words[i + 1] for i, w in enumerate(words)
                  if w.upper() in ("FROM", "INTO", "UPDATE") and i + 1 < len(words)
                  and not words[i + 1].startswith("(")), "-")
    return f"{words[0].upper()} {table}"


@event.listens_for(main.engine.sync_engine, "before_cursor_execute")
def before(conn, cursor, sql, params, context, many):
    conn.info["t0"] = clock()


@event.listens_for(main.engine.sync_engine, "after_cursor_execute")
def after(conn, cursor, sql, params, context, many):
    rec = current.get()
    if rec is not None:
        rec["sql"].append((label(sql), round((clock() - conn.info["t0"]) * 1000, 2)))


def timed(name, original):
    def wrapper(self, *a, **k):
        start = clock()
        try:
            return original(self, *a, **k)
        finally:
            rec = current.get()
            if rec is not None:
                rec[name] = rec.get(name, 0) + (clock() - start) * 1000
    return wrapper


# connect: espera de una conexión libre más pre_ping; _do_get: solo la espera.
sqlalchemy.pool.Pool.connect = timed("pool", sqlalchemy.pool.Pool.connect)
pool_class = type(main.engine.sync_engine.pool)
pool_class._do_get = timed("pool_wait", pool_class._do_get)
dialect = main.engine.sync_engine.dialect
for action in ("do_commit", "do_rollback"):
    def make(name, original):
        def wrapper(connection):
            start = clock()
            try:
                return original(connection)
            finally:
                rec = current.get()
                if rec is not None:
                    rec[name] = rec.get(name, 0) + (clock() - start) * 1000
        return wrapper
    setattr(dialect, action, make(action, getattr(dialect, action)))

lag: list[float] = []


async def loop_lag():
    while True:
        start = clock()
        await asyncio.sleep(0.005)
        lag.append((clock() - start - 0.005) * 1000)
        if len(lag) > 2000:
            del lag[:1000]


started = False
busy = 0


async def app(scope, receive, send):
    global started, busy
    if not started and scope["type"] == "http":
        started = True
        asyncio.create_task(loop_lag())
    if scope["type"] != "http" or scope["path"] != "/v1/holds" or scope["method"] != "POST":
        return await main.app(scope, receive, send)
    rec = {"sql": [], "in_flight": busy, "at": time.time()}
    token = current.set(rec)
    busy += 1
    start = clock()

    async def wrapped(message):
        if message["type"] == "http.response.start":
            rec["status"] = message["status"]
        await send(message)

    try:
        await main.app(scope, receive, wrapped)
    finally:
        busy -= 1
        rec["total"] = (clock() - start) * 1000
        rec["lag_max"] = max(lag[-100:], default=0)
        current.reset(token)
        out.write(json.dumps(rec) + "\n")
