"""Idempotency-Key per user, 24 h (SAD 3.1). Checked before anything else."""
import hashlib
import json
import uuid
from typing import NamedTuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ticketguard_common.errors import ProblemError, service_unavailable


class Stored(NamedTuple):
    status: int | None  # None: the original request is still in progress (or died without answering)
    response: dict | None


def request_hash(operation: str, body: dict) -> str:
    canonical = json.dumps([operation, body], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


async def claim(session: AsyncSession, user: str, key: uuid.UUID, digest: str) -> Stored | None:
    """Reserves the key (None). If another request is reserving it, waits for it to finish."""
    fresh = (await session.execute(text(
        "INSERT INTO idempotency_keys AS i (user_id, key, request_hash) VALUES (:u, :k, :h) "
        "ON CONFLICT (user_id, key) DO UPDATE SET request_hash = excluded.request_hash, "
        "status = NULL, response = NULL, created_at = now() "
        "WHERE i.created_at < now() - interval '24 hours' RETURNING 1"),
        {"u": user, "k": key, "h": digest})).first()
    if fresh:
        return None
    stored = (await session.execute(text(
        "SELECT request_hash, status, response FROM idempotency_keys "
        "WHERE user_id = :u AND key = :k"), {"u": user, "k": key})).first()
    if stored is None:  # the purge deleted it between the two queries
        raise service_unavailable()
    if stored.request_hash != digest:
        raise ProblemError(422, "idempotency_key_reuse", "Idempotency key reused",
                           "The key was already used with a different body.")
    return Stored(stored.status, stored.response)


async def store(session: AsyncSession, user: str, key: uuid.UUID, status: int,
                response: dict) -> None:
    await session.execute(text(
        "UPDATE idempotency_keys SET status = :status, response = CAST(:response AS json) "
        "WHERE user_id = :u AND key = :k"),
        {"status": status, "response": json.dumps(response), "u": user, "k": key})
