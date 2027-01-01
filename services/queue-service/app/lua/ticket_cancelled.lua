-- ARGV: event, holder, payer, ticket_id
-- Clears holder's ticket notice; once every ticket paid by payer in this event is cancelled, lets payer rejoin.
local raw = redis.call('HGET', P .. 'tickets', ARGV[2])
if raw then
  local ok, info = pcall(cjson.decode, raw)
  if (not ok) or (info.ticket_id == ARGV[4]) then
    redis.call('HDEL', P .. 'tickets', ARGV[2])
  end
end
local left = redis.call('HINCRBY', P .. 'buyer_tickets', ARGV[3], -1)
if left <= 0 then
  redis.call('HDEL', P .. 'buyer_tickets', ARGV[3])
  redis.call('SREM', P .. 'buyers', ARGV[3])
end
return 'APPLIED'
