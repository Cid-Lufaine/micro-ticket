-- KEYS[1] = lock. ARGV: event, token, ttl_ms, inactivity_ms, margin_ms, expire (0|1), batch,
-- correlation_id, passes...
if redis.call('GET', KEYS[1]) ~= ARGV[2] then return {'LOST'} end
redis.call('PEXPIRE', KEYS[1], ARGV[3])
local batch, correlation = tonumber(ARGV[7]), ARGV[8]
local m = meta()
local expired, admitted = 0, 0
if ARGV[6] == '1' then
  for _, user in ipairs(redis.call('ZRANGEBYSCORE', INACTIVE, '-inf', now, 'LIMIT', 0, batch)) do
    finish(user, 'EXPIRED', 'INACTIVE', correlation)
    expired = expired + 1
  end
end
local st = state(m)
if terminal(m) then
  -- In batches: a queue of 60,000 must not block Redis.
  local cancelled = m.sale_status == 'CANCELLED'
  for _, user in ipairs(redis.call('ZRANGE', WAITING, 0, batch - 1)) do
    finish(user, 'LEFT', cancelled and 'EVENT_CANCELLED' or 'EVENT_CLOSED', correlation)
  end
  if cancelled then
    for _, user in ipairs(redis.call('SRANDMEMBER', ADMITTED, batch)) do
      finish(user, 'DONE', 'EVENT_CANCELLED', correlation)
    end
  end
elseif st == 'SOLD_OUT' then
  -- Nothing is free or held: neither those waiting nor those choosing seats can buy any more (IMP-53).
  for _, user in ipairs(redis.call('ZRANGE', WAITING, 0, batch - 1)) do
    finish(user, 'LEFT', 'SOLD_OUT', correlation)
  end
  for _, user in ipairs(redis.call('SRANDMEMBER', ADMITTED, batch)) do
    -- The last buyer, if their hold.closed has not arrived yet.
    local bought = redis.call('SISMEMBER', P .. 'buyers', user) == 1
    finish(user, 'DONE', bought and 'PAID' or 'SOLD_OUT', correlation)
  end
elseif st == 'ADMITTING' and redis.call('EXISTS', WAITING) == 1 then
  local passes = {}
  for i = 9, #ARGV do passes[#passes + 1] = ARGV[i] end
  admitted = admit(m, passes, tonumber(ARGV[4]), tonumber(ARGV[5]), correlation)
end
local waiting, active = redis.call('ZCARD', WAITING), redis.call('SCARD', ADMITTED)
if terminal(m) and waiting + active == 0 then
  redis.call('SREM', EVENTS, event)
  st = 'ENDED'
end
return {'OK', st, admitted, expired, waiting, active, recent()}
