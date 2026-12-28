"""Availability read view in redis-cache (SAD 2.2): a disposable copy fed by reservation's messages.

One hash per event, one field per zone. The version is monotonic per zone: an older or repeated
message never overwrites a newer one, even with two catalog instances consuming at once.
"""
import json
import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger("catalog.availability")

# KEYS[1] hash; ARGV: zone_id, version, value. Returns 1 if stored.
_STORE = """
local current = redis.call('HGET', KEYS[1], ARGV[1])
if current and cjson.decode(current)['version'] >= tonumber(ARGV[2]) then return 0 end
redis.call('HSET', KEYS[1], ARGV[1], ARGV[3])
return 1
"""

FIELDS = ("zone_id", "available", "held", "sold", "version", "as_of")


def key(event_id: str) -> str:
    return f"availability:{event_id}"


class AvailabilityCache:
    def __init__(self, redis: Redis):
        self.redis = redis
        self._store = redis.register_script(_STORE)

    async def store(self, event_id: str, zones: list[dict]) -> None:
        for zone in zones:
            value = json.dumps({f: zone[f] for f in FIELDS})
            await self._store(keys=[key(event_id)], args=[zone["zone_id"], int(zone["version"]), value])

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
