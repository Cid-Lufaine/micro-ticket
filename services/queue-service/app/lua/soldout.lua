-- ARGV: event, 1 = every seat sold | 0 = a seat went back on sale, occurred_at_us
-- Like status.lua: a message older than the last one applied changes nothing. tick.lua empties the queue.
local m = meta()
if m.sold_out_at and tonumber(ARGV[3]) < tonumber(m.sold_out_at) then return 'STALE' end
redis.call('HSET', META, 'sold_out', ARGV[2], 'sold_out_at', ARGV[3])
return 'OK'
