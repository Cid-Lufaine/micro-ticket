-- ARGV: lower user, higher user, since (ms), 1 = created | 0 = removed, occurred_at (µs)
-- Friends of each user: ZSET with the date of the friendship as score (R4: 24 h before the sale).
-- A message older than the last one applied to the pair changes nothing (they arrive in no guaranteed order).
local a, b = ARGV[1], ARGV[2]
local pair = a .. ':' .. b
local last = redis.call('HGET', 'q:friendship:changed', pair)
if last and tonumber(last) > tonumber(ARGV[5]) then return 'STALE' end
redis.call('HSET', 'q:friendship:changed', pair, ARGV[5])
if ARGV[4] == '1' then
  redis.call('ZADD', 'q:friends:' .. a, ARGV[3], b)
  redis.call('ZADD', 'q:friends:' .. b, ARGV[3], a)
else
  redis.call('ZREM', 'q:friends:' .. a, b)
  redis.call('ZREM', 'q:friends:' .. b, a)
end
return 'APPLIED'
