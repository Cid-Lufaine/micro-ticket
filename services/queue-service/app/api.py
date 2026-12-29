"""Public API of the queue (UC07, UC08)."""
import math
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, FastAPI, Response
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import OutOfMemoryError
from redis.exceptions import TimeoutError as RedisTimeoutError

from ticketguard_common.auth import BuyerUser, RegularUser
from ticketguard_common.errors import (ProblemError, not_found, problem_response,
                                       service_unavailable)

from . import metrics
from .store import Entry, QueueStore

QUEUE_FULL_RETRY_SEC = 120


def poll_after(position: int, rate: int) -> int:
    """From 2 to 10 s: a quarter of the estimated wait."""
    return min(10, max(2, math.ceil(position / rate / 4)))


def _iso(ms: str) -> str:
    return datetime.fromtimestamp(int(ms) / 1000, UTC).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")


def present(event: str, entry: Entry) -> dict:
    f = entry.fields
    body = {"entry_id": f["entry_id"], "event_id": event, "status": f["status"],
            "joined_at": _iso(f["joined_at"])}
    if entry.status == "WAITING" and entry.position:
        body |= {"position": entry.position, "poll_after": poll_after(entry.position, entry.rate)}
    elif entry.status == "ADMITTED":
        body["admission_pass"] = f["pass_id"]
        if "first_hold_seen" not in f:  # after the first hold it no longer expires by time
            body["inactive_expires_at"] = _iso(f["inactive_expires_at"])
    elif "ended_reason" in f:
        body["ended_reason"] = f["ended_reason"]
    if (s := entry.social) is not None:  # IMP-48: only in GET, and only the fields that apply
        if s.friends_admitted:
            body["friends_admitted"] = s.friends_admitted
        if s.holder_ticket:
            body["holder_ticket"] = s.holder_ticket
        if s.purchased:
            body["has_purchased"] = True
    return body


def install_api(app: FastAPI, store: QueueStore) -> None:
    router = APIRouter(prefix="/v1/queues/{event_id}/entries")

    @router.post("")
    async def join(event_id: uuid.UUID, user: BuyerUser, response: Response):
        event = str(event_id)
        code, entry = await store.join(event, user.user_id)
        if code == "NOT_FOUND":
            raise ProblemError(404, "event_not_found", "Event not found")
        if code == "NOT_OPEN":
            raise ProblemError(409, "queue_not_open", "Queue not open")
        if code == "SOLD_OUT":
            raise ProblemError(409, "sold_out", "Sold out", "Every ticket of this event has been sold.")
        if code == "ALREADY_PURCHASED":
            raise ProblemError(409, "already_has_ticket", "Already has a ticket",
                               "You already completed a purchase for this event.")
        if code == "FULL":
            metrics.QUEUE_FULL.labels(event).inc()
            raise ProblemError(503, "queue_full", "Queue is full", "Try again in a few minutes.",
                               retry_after=QUEUE_FULL_RETRY_SEC)
        if code == "CREATED" and entry.status == "ADMITTED":  # direct entry
            metrics.ADMISSIONS.labels(event).inc()
        response.status_code = 202 if code == "CREATED" else 200
        response.headers["Cache-Control"] = "no-store"
        return present(event, entry)

    @router.get("/{entry_id}")
    async def read(event_id: uuid.UUID, entry_id: uuid.UUID, user: RegularUser,
                   response: Response):
        entry = await store.get(str(event_id), user.user_id, str(entry_id))
        if entry is None:
            raise not_found()
        response.headers["Cache-Control"] = "no-store"
        return present(str(event_id), entry)

    @router.delete("/{entry_id}", status_code=204)
    async def leave(event_id: uuid.UUID, entry_id: uuid.UUID, user: RegularUser):
        if not await store.leave(str(event_id), user.user_id, str(entry_id)):
            raise not_found()

    app.include_router(router)

    async def unavailable(_, exc):
        return problem_response(service_unavailable(retry_after=5))

    for error in (RedisConnectionError, RedisTimeoutError, OutOfMemoryError):
        app.add_exception_handler(error, unavailable)
