-- ARGV: event, sale status, opening_ms, occurred_at_us
-- It may arrive before event.published: it is stored and takes effect once the capacity is known.
local m = meta()
if terminal(m) then return 'TERMINAL' end
if m.status_at and tonumber(ARGV[4]) < tonumber(m.status_at) then return 'STALE' end
redis.call('HSET', META, 'sale_status', ARGV[2], 'status_at', ARGV[4])
if ARGV[2] == 'ON_SALE' and (not m.sale_at_src or tonumber(ARGV[4]) >= tonumber(m.sale_at_src)) then
  redis.call('HSET', META, 'sale_at', ARGV[3], 'sale_at_src', ARGV[4])
end
redis.call('SADD', EVENTS, event)
return 'OK'
