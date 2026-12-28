"""Availability read view in redis-cache (SAD 2.2): a disposable copy fed by reservation's messages.

One hash per event, one field per zone; the taken seats go in a second hash, read only by the seat map. The version is monotonic per zone: an older or repeated
message never overwrites a newer one, even with two catalog instances consuming at once.
"""
import json
import logging
from datetime import UTC, datetime

from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger("catalog.availability")

# KEYS: counts, taken seats; ARGV: zone_id, version, counts, taken seats. Returns 1 if stored.
_STORE = """
local current = redis.call('HGET', KEYS[1], ARGV[1])
if current and cjson.decode(current)['version'] >= tonumber(ARGV[2]) then return 0 end
redis.call('HSET', KEYS[1], ARGV[1], ARGV[3])
redis.call('HSET', KEYS[2], ARGV[1], ARGV[4])
return 1
"""

FIELDS = ("zone_id", "available", "held", "sold", "version", "as_of")


def key(event_id: str) -> str:
    return f"availability:{event_id}"


def seats_key(event_id: str) -> str:
    return f"availability-seats:{event_id}"


def is_stale(as_of: str | None, max_age_sec: float) -> bool:
    """S4: older than the limit (reservation or the broker is down) or never received."""
    return as_of is None or (datetime.now(UTC) - datetime.fromisoformat(as_of)).total_seconds() > max_age_sec


class AvailabilityCache:
    def __init__(self, redis: Redis):
        self.redis = redis
        self._store = redis.register_script(_STORE)

    async def store(self, event_id: str, zones: list[dict]) -> None:
        for zone in zones:
            value = json.dumps({f: zone[f] for f in FIELDS})
            seats = json.dumps({"unavailable": zone.get("unavailable"), "as_of": zone["as_of"]})
            await self._store(keys=[key(event_id), seats_key(event_id)],
                              args=[zone["zone_id"], int(zone["version"]), value, seats])

    async def taken(self, event_id: str, zone_id: str) -> tuple[list[str] | None, str | None]:
        """(taken seats, as_of) of a zone; (None, None) if they are not known."""
        try:
            raw = await self.redis.hget(seats_key(event_id), zone_id)
        except (RedisError, OSError) as exc:
            log.warning("redis-cache unavailable: %s", type(exc).__name__)
            return None, None
        found = json.loads(raw) if raw else {}
        return (found["unavailable"], found["as_of"]) if found.get("unavailable") is not None else (None, None)

    async def read(self, event_id: str) -> list[dict] | None:
        """None if the cache cannot be reached: the caller answers with stale data, not an error."""
        try:
            raw = await self.redis.hgetall(key(event_id))
        except (RedisError, OSError) as exc:
            log.warning("redis-cache unavailable: %s", type(exc).__name__)
            return None
        return sorted((json.loads(v) for v in raw.values()), key=lambda z: z["zone_id"])

    # Message handlers (SqlProcessor: they run inside the processed_messages transaction).
    async def on_changed(self, _session, envelope) -> None:
        d = envelope.data
        await self.store(d["event_id"], [d])

    async def on_snapshot(self, _session, envelope) -> None:
        await self.store(envelope.data["event_id"], envelope.data["zones"])
