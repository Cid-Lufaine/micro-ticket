-- ARGV: evento, capacidad, apertura_ms, antelación_ms, tasa, tope, occurred_at_us
local m = meta()
if m.published_at and tonumber(ARGV[7]) < tonumber(m.published_at) then return 'STALE' end
redis.call('HSET', META, 'capacity', ARGV[2], 'max_entries', 3 * tonumber(ARGV[2]),
  'opens_before', ARGV[4], 'rate', ARGV[5], 'cap', ARGV[6], 'published_at', ARGV[7])
if not m.sale_at_src or tonumber(ARGV[7]) >= tonumber(m.sale_at_src) then
  redis.call('HSET', META, 'sale_at', ARGV[3], 'sale_at_src', ARGV[7])
end
if not terminal(m) then redis.call('SADD', EVENTS, event) end
return 'OK'
