"""CPU of reservation by route and by background task, without changing the service (variants/cpu.event.yaml).

Adds the CPU time of each step of the event loop to the label of its context. Needs
`--loop asyncio` (uvloop cannot be instrumented): the absolute cost goes up a little; the split is what matters.
Every second it writes a cumulative line to /prof/cpu-<host>.jsonl.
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

label = contextvars.ContextVar("cpu_label", default="HTTP server (read and write)")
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
    return f"consumer {message.type}"


tagged(Consumer, "run", "consumer: connection and acks")
tagged(Consumer, "_on_message", kind)
tagged(SqlOutboxRelay, "run", "outbox: connection and confirmations")
tagged(SqlOutboxRelay, "flush", "outbox: publish")
tagged(SqlOutboxRelay, "lag_seconds", "outbox: measure lag")
tagged(Sweeper, "run", "sweep")
tagged(AvailabilityPublisher, "run", "availability")
for part in ("checks", "expiry", "refunds"):
    tagged(Reconciler, f"run_{part}", f"reconciler {part}")
from app import main  # noqa: E402  (after wrapping: it binds the methods on import)


def count(counter):
    def listener(*_):
        counter[label.get()] += 1
    return listener


for e in (main.engine, main.background):
    event.listen(e.sync_engine, "before_cursor_execute", count(sql))
    event.listen(e.sync_engine, "commit", count(commits))
    event.listen(e.sync_engine, "rollback", count(commits))
    dialect, name = e.sync_engine.dialect, "API" if e is main.engine else "background"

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
    label.set("instrument")
    started = time.perf_counter()
    while True:
        worst = 0.0
        for _ in range(20):
            t = time.perf_counter()
            await asyncio.sleep(0.05)
            worst = max(worst, time.perf_counter() - t - 0.05)
        out.write(json.dumps({
            "at": time.time(), "s": time.perf_counter() - started, "process": time.process_time(),
            "loop": time.thread_time(), "cpu": cpu, "steps": steps, "calls": calls, "sql": sql,
            "pings": pings, "commits": commits, "pool_wait_ms": waits, "wait_max": wait_max,
            "logs": logs, "gc": gc_time, "loop_lag_ms": worst * 1000}) + "\n")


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
