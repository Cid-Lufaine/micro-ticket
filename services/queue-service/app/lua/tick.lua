-- KEYS[1] = lock. ARGV: evento, token, ttl_ms, inactividad_ms, margen_ms, vencer (0|1), lote,
-- correlation_id, pases...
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
  -- Por lotes: una fila de 60 000 no puede bloquear Redis.
  local cancelled = m.sale_status == 'CANCELLED'
  for _, user in ipairs(redis.call('ZRANGE', WAITING, 0, batch - 1)) do
    finish(user, 'LEFT', cancelled and 'EVENT_CANCELLED' or 'EVENT_CLOSED', correlation)
  end
  if cancelled then
    for _, user in ipairs(redis.call('SRANDMEMBER', ADMITTED, batch)) do
      finish(user, 'DONE', 'EVENT_CANCELLED', correlation)
    end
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
