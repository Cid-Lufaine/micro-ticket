-- ARGV: usuario menor, usuario mayor, since (ms), 1 = alta | 0 = baja, occurred_at (µs)
-- Amigos de cada usuario: ZSET con la fecha de la amistad como puntuación (R4: 24 h antes de la venta).
-- Un mensaje más viejo que el último aplicado a la pareja no cambia nada (llegan sin orden garantizado).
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
