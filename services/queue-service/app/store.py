"""Atomic operations of the queue on redis-queue: one Lua script per transition."""
import json
import secrets
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from redis.asyncio import Redis

from ticketguard_common.context import current_correlation_id
from ticketguard_common.messaging.redis_stream import LUA_DEDUP

from .settings import Settings

LUA = Path(__file__).parent / "lua"
LOCK_KEY = "q:admission:lock"
EVENTS_KEY = "q:events"
BATCH = 200  # entries per tick; covers the maximum rate (1000/s) with its 0.2 s burst
FRIENDSHIP_MIN_AGE_MS = 24 * 3_600_000  # R4: only friendships 24 h older than the sale count


def new_pass() -> str:
    return secrets.token_urlsafe(16)  # 128 bits


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


@dataclass(frozen=True)
class Social:
    """Notices of the queue (IMP-48): friends in the buying phase, ticket received and purchase made."""
    friends_admitted: list[str] = field(default_factory=list)
    holder_ticket: dict | None = None
    purchased: bool = False


@dataclass(frozen=True)
class Entry:
    fields: dict[str, str]
    position: int | None
    rate: int
    social: Social | None = field(default=None, compare=False)  # extra: not part of the state of the queue

    @property
    def status(self) -> str:
        return self.fields["status"]


def _entry(rank, rate, fields) -> Entry:
    if not isinstance(fields, dict):
        fields = dict(zip(fields[::2], fields[1::2], strict=True))
    rank = -1 if rank is None else int(rank)
    return Entry(fields, rank + 1 if rank >= 0 else None, int(rate or 1))


class QueueStore:
    """Needs a Redis client with decode_responses=True."""

    def __init__(self, redis: Redis, settings: Settings):
        self.redis, self.s = redis, settings
        common = (LUA / "common.lua").read_text(encoding="utf-8")
        dedup = LUA_DEDUP.format(key=1) + "\n"

        def script(name: str, prefix: str = ""):
            return redis.register_script(
                prefix + common + (LUA / f"{name}.lua").read_text(encoding="utf-8"))

        self._join, self._leave, self._tick = script("join"), script("leave"), script("tick")
        self._published, self._status, self._hold, self._ticket, self._ticket_cancelled, self._soldout = (
            script(n, dedup) for n in ("published", "status", "hold", "ticket", "ticket_cancelled", "soldout"))
        self._friendship = redis.register_script(
            dedup + (LUA / "friendship.lua").read_text(encoding="utf-8"))
        self._lock = redis.register_script(
            "if redis.call('GET', KEYS[1]) == ARGV[1] then "
            "redis.call('PEXPIRE', KEYS[1], ARGV[2]) return 1 end "
            "return redis.call('SET', KEYS[1], ARGV[1], 'NX', 'PX', ARGV[2]) and 1 or 0")
        self._unlock = redis.register_script(
            "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end "
            "return 0")

    @property
    def _inactivity(self) -> tuple[int, int]:
        return _ms(self.s.inactivity_limit_sec), _ms(self.s.inactivity_grace_sec)

    async def join(self, event: str, user: str) -> tuple[str, Entry | None]:
        code, *view = await self._join(args=[
            event, user, str(uuid.uuid4()), new_pass(), *self._inactivity,
            current_correlation_id()])
        return code, _entry(*view) if view else None

    async def get(self, event: str, user: str, entry_id: str) -> Entry | None:
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.zrank(f"q:{event}:waiting", user)
            pipe.hmget(f"q:{event}:meta", "rate", "sale_at")
            pipe.hgetall(f"q:{event}:entry:{user}")
            pipe.zrange(f"q:friends:{user}", 0, -1, withscores=True)
            pipe.hget(f"q:{event}:tickets", user)
            pipe.sismember(f"q:{event}:buyers", user)
            rank, (rate, sale_at), fields, friends, ticket, bought = await pipe.execute()
        # Only the user's own entry is looked at: someone else's looks the same as a missing one.
        if fields.get("entry_id") != entry_id:
            return None
        entry = _entry(rank, rate, fields)
        shopping = []
        if entry.status in ("WAITING", "ADMITTED") and friends and sale_at:
            limit = int(sale_at) - FRIENDSHIP_MIN_AGE_MS
            eligible = [f for f, since in friends if since <= limit]
            if eligible:
                flags = await self.redis.smismember(f"q:{event}:admitted", eligible)
                shopping = [f for f, on in zip(eligible, flags, strict=True) if on]
        return replace(entry, social=Social(shopping, json.loads(ticket) if ticket else None, bool(bought)))

    async def leave(self, event: str, user: str, entry_id: str) -> bool:
        return await self._leave(args=[event, user, entry_id, current_correlation_id()]) == "OK"

    async def published(self, dedup_key: str, event: str, capacity: int, sale_at_ms: int,
                        occurred_us: int, opens_before_ms: int | None = None) -> str:
        """opens_before_ms comes from queue_opens_at; without it QUEUE_OPENS_BEFORE_SALE_MIN is used."""
        if opens_before_ms is None:
            opens_before_ms = self.s.queue_opens_before_sale_min * 60_000
        return await self._published(keys=[dedup_key], args=[
            event, capacity, sale_at_ms, opens_before_ms,
            self.s.admission_rate_per_sec, self.s.admission_cap_active_passes, occurred_us])

    async def status_changed(self, dedup_key: str, event: str, status: str, sale_at_ms: int,
                             occurred_us: int) -> str:
        return await self._status(keys=[dedup_key], args=[event, status, sale_at_ms, occurred_us])

    async def hold(self, dedup_key: str, event: str, user: str, pass_id: str, kind: str,
                   reason: str = "", attempts: int = 0) -> str:
        return await self._hold(keys=[dedup_key], args=[
            event, user, pass_id, kind, reason, attempts, self.s.max_failed_attempts,
            current_correlation_id()])

    async def friendship(self, dedup_key: str, low: str, high: str, since_ms: int, active: bool,
                         occurred_us: int) -> str:
        return await self._friendship(keys=[dedup_key], args=[low, high, since_ms, int(active), occurred_us])

    async def ticket(self, dedup_key: str, event: str, holder: str, payer: str, ticket_id: str,
                     seat_id: str) -> str:
        return await self._ticket(keys=[dedup_key], args=[event, holder, payer, ticket_id, seat_id])

    async def ticket_cancelled(self, dedup_key: str, event: str, holder: str, payer: str,
                               ticket_id: str) -> str:
        return await self._ticket_cancelled(keys=[dedup_key], args=[event, holder, payer, ticket_id])

    async def sold_out(self, dedup_key: str, event: str, sold_out: bool, occurred_us: int) -> str:
        return await self._soldout(keys=[dedup_key], args=[event, int(sold_out), occurred_us])

    async def lock(self, token: str) -> bool:
        return bool(await self._lock(keys=[LOCK_KEY], args=[
            token, _ms(self.s.admission_lock_ttl_sec)]))

    async def unlock(self, token: str) -> None:
        await self._unlock(keys=[LOCK_KEY], args=[token])

    async def tick(self, token: str, event: str, *, expire: bool = True) -> list:
        return await self._tick(keys=[LOCK_KEY], args=[
            event, token, _ms(self.s.admission_lock_ttl_sec), *self._inactivity, int(expire),
            BATCH, str(uuid.uuid4()), *(new_pass() for _ in range(BATCH))])
