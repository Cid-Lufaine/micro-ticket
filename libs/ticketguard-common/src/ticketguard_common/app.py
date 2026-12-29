"""Application factory: middleware, errors, /health, /metrics and background tasks."""
import asyncio
import logging
import socket
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.datastructures import Headers, MutableHeaders

from .context import accept_or_new, correlation_id
from .errors import ProblemError, install_error_handlers, problem_response, service_unavailable
from .logs import configure_logging
from .metrics import HTTP_DURATION

log = logging.getLogger("ticketguard.http")
AsyncFn = Callable[[], Awaitable[None]]
# `docker exec <container> touch /tmp/draining`: it stops being ready, the gateway sends it no more requests, and it
# can be stopped without cutting any (scripts/upgrade_rollback.sh).
DRAINING = Path("/tmp/draining")
_QUIET = {"/health/live", "/health/ready", "/metrics"}


class RequestMiddleware:
    """X-Request-ID, X-Served-By, one log line and one metric per request, and 500 as problem+json."""

    def __init__(self, app, service: str):
        self.app, self.service, self.host = app, service, socket.gethostname()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = accept_or_new(Headers(scope=scope).get("x-request-id"))
        token = correlation_id.set(request_id)
        start, status, started = time.perf_counter(), 500, False

        async def wrapped(message):
            nonlocal status, started
            if message["type"] == "http.response.start":
                status, started = message["status"], True
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Served-By"] = self.host
            await send(message)

        try:
            await self.app(scope, receive, wrapped)
        except Exception:
            log.exception("Unhandled error")
            if started:
                raise
            error = ProblemError(500, "internal_error", "Internal error")
            await problem_response(error)(scope, receive, wrapped)
        finally:
            # The route template, not the URL: avoids unbounded cardinality.
            route = getattr(scope.get("route"), "path", "unmatched")
            elapsed = time.perf_counter() - start
            HTTP_DURATION.labels(self.service, scope["method"], route, str(status)).observe(elapsed)
            if route not in _QUIET:
                log.info("request", extra={"method": scope["method"], "route": route,
                                           "status": status, "duration_ms": round(elapsed * 1000, 1)})
            correlation_id.reset(token)


async def supervise(task: AsyncFn) -> None:
    """A background task that fails is restarted; it never dies silently."""
    while True:
        try:
            await task()
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Task %s failed, restarting in 1 s: %s: %s",
                        getattr(task, "__qualname__", task), type(exc).__name__, exc)
            await asyncio.sleep(1)


def create_app(service: str, *, log_level: str = "INFO", checks: Sequence[AsyncFn] = (),
               tasks: Sequence[AsyncFn] = (), on_shutdown: Sequence[AsyncFn] = ()) -> FastAPI:
    configure_logging(service, log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        running = [asyncio.create_task(supervise(t)) for t in tasks]
        try:
            yield
        finally:
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)
            for close in on_shutdown:
                await close()

    app = FastAPI(title=service, lifespan=lifespan)
    app.add_middleware(RequestMiddleware, service=service)
    install_error_handlers(app)

    @app.get("/health/live", include_in_schema=False)
    async def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    async def ready():
        if DRAINING.exists():
            raise service_unavailable(retry_after=5)
        try:
            async with asyncio.timeout(1.5):
                for check in checks:
                    await check()
        except Exception as exc:
            log.warning("Not ready: %s: %s", type(exc).__name__, exc)
            raise service_unavailable(retry_after=5) from exc
        return {"status": "ok"}

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app
