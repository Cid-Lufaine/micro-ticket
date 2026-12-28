"""CPU de reservation por ruta y por tarea de fondo, sin cambiar el servicio (variants/cpu.event.yaml).

Suma el tiempo de CPU de cada paso del bucle de eventos en la etiqueta de su contexto. Necesita
`--loop asyncio` (uvloop no se puede instrumentar): el coste absoluto sube algo; importa el reparto.
Cada segundo escribe una línea acumulada en /prof/cpu-<host>.jsonl.
"""
import asyncio
import collections
import contextvars
import gc
import json
import logging
import re
import socket
import time

from sqlalchemy import event

from app.availability import AvailabilityPublisher
from app.reconciler import Reconciler
from app.sweeper import Sweeper
from ticketguard_common.messaging.consumer import Consumer
from ticketguard_common.messaging.sql import SqlOutboxRelay

label = contextvars.ContextVar("cpu_label", default="servidor HTTP (leer y escribir)")
cpu, steps, calls, sql, pings, commits = (collections.Counter() for _ in range(6))
waits, wait_max = collections.Counter(), collections.defaultdict(float)
logs = {"n": 0, "bytes": 0, "cpu": 0.0}
gc_time = {"t": 0.0, "n": 0}
lag = []
out = open(f"/prof/cpu-{socket.gethostname()}.jsonl", "w", buffering=1)
ids = re.compile(r"[0-9a-f]{8}-[0-9a-f-]{27}")

run = asyncio.events.Handle._run


def timed(self):
    start = time.thread_time()
    try:
        return run(self)
    finally:
        name = self._context.get(label, label.get()) if self._context is not None else label.get()
        cpu[name] += time.thread_time() - start
        steps[name] += 1


asyncio.events.Handle._run = timed


def tagged(cls, method, name):
    original = getattr(cls, method)

    async def wrapper(self, *args, **kwargs):
        tag = name(*args) if callable(name) else name
        token = label.set(tag)
        calls[tag] += 1
        try:
            return await original(self, *args, **kwargs)
        finally:
            if not callable(name):
                label.reset(token)
    setattr(cls, method, wrapper)


def kind(_channel, message):
    return f"consumidor {message.type}"


tagged(Consumer, "run", "consumidor: conexión y acks")
tagged(Consumer, "_on_message", kind)
tagged(SqlOutboxRelay, "run", "outbox: conexión y confirmaciones")
tagged(SqlOutboxRelay, "flush", "outbox: publicar")
tagged(SqlOutboxRelay, "lag_seconds", "outbox: medir retraso")
tagged(Sweeper, "run", "barrido")
tagged(AvailabilityPublisher, "run", "disponibilidad")
for part in ("checks", "expiry", "refunds"):
    tagged(Reconciler, f"run_{part}", f"reconciliador {part}")
from app import main  # noqa: E402  (después de envolver: enlaza los métodos al importarse)


def count(counter):
    def listener(*_):
        counter[label.get()] += 1
    return listener


for e in (main.engine, main.background):
    event.listen(e.sync_engine, "before_cursor_execute", count(sql))
    event.listen(e.sync_engine, "commit", count(commits))
    event.listen(e.sync_engine, "rollback", count(commits))
    dialect, name = e.sync_engine.dialect, "API" if e is main.engine else "fondo"

    def ping(conn, original=dialect.do_ping):
        pings[label.get()] += 1
        return original(conn)
    dialect.do_ping = ping
    pool = e.sync_engine.pool

    def get(original=pool._do_get, name=name):
        start = time.perf_counter()
        try:
            return original()
        finally:
            ms = (time.perf_counter() - start) * 1000
            waits[f"{name} {label.get()}"] += ms
            wait_max[name] = max(wait_max[name], ms)
    pool._do_get = get

for handler in logging.getLogger().handlers:
    def emit(record, original=handler.emit, handler=handler):
        start = time.thread_time()
        original(record)
        logs["cpu"] += time.thread_time() - start
        logs["n"] += 1
    handler.emit = emit


def collected(phase, _info):
    if phase == "start":
        gc_time["t0"] = time.thread_time()
    else:
        gc_time["t"] += time.thread_time() - gc_time["t0"]
        gc_time["n"] += 1


gc.callbacks.append(collected)


async def report():
    label.set("instrumento")
    started = time.perf_counter()
    while True:
        worst = 0.0
        for _ in range(20):
            t = time.perf_counter()
            await asyncio.sleep(0.05)
            worst = max(worst, time.perf_counter() - t - 0.05)
        out.write(json.dumps({
            "at": time.time(), "s": time.perf_counter() - started, "proceso": time.process_time(),
            "bucle": time.thread_time(), "cpu": cpu, "pasos": steps, "llamadas": calls, "sql": sql,
            "pings": pings, "fin_tx": commits, "espera_pool_ms": waits, "espera_max": wait_max,
            "logs": logs, "gc": gc_time, "retraso_bucle_ms": worst * 1000}) + "\n")


class App:
    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            asyncio.get_running_loop().create_task(report())
            return await main.app(scope, receive, send)
        tag = f"{scope['method']} {ids.sub('{id}', scope['path'])}"
        label.set(tag)

        async def sent(message):
            if message["type"] == "http.response.start":
                calls[f"{tag} → {message['status']}"] += 1
            await send(message)
        await main.app(scope, receive, sent)


app = App()
