-- Prefix of every script. ARGV[1] = event. The keys are derived here: redis-queue is a
-- single instance (ADR-03), not a cluster.
-- A Redis script is not undone if it fails halfway: validations go before any write.
local event = ARGV[1]
local P = 'q:' .. event .. ':'
local META, WAITING, ADMITTED = P .. 'meta', P .. 'waiting', P .. 'admitted'
local INACTIVE, RECENT = P .. 'inactive', P .. 'recent'
-- Remembers the passes expired by inactivity even if the user went back to the queue (D5).
local function expired_key(pass) return P .. 'expired:' .. pass end
local EVENTS, OUTBOX = 'q:events', 'q:outbox'
local BURST_SEC, ENTRY_TTL_SEC = 0.2, 86400

local clock = redis.call('TIME')
local now = clock[1] * 1000 + math.floor(clock[2] / 1000)

local function entry_key(user) return P .. 'entry:' .. user end

local function iso(ms)
  local s = math.floor(ms / 1000)
  local z = math.floor(s / 86400) + 719468
  local era = math.floor(z / 146097)
  local doe = z - era * 146097
  local yoe = math.floor((doe - math.floor(doe / 1460) + math.floor(doe / 36524)
    - math.floor(doe / 146096)) / 365)
  local doy = doe - (365 * yoe + math.floor(yoe / 4) - math.floor(yoe / 100))
  local mp = math.floor((5 * doy + 2) / 153)
  local day = doy - math.floor((153 * mp + 2) / 5) + 1
  local month = mp < 10 and mp + 3 or mp - 9
  local year = yoe + era * 400 + (month <= 2 and 1 or 0)
  local sod = s % 86400
  return string.format('%04d-%02d-%02dT%02d:%02d:%02d.%03dZ', year, month, day,
    math.floor(sod / 3600), math.floor(sod / 60) % 60, sod % 60, ms % 1000)
end

-- Each pass is granted once and ends once: the message id is derived from the pass (128 bits).
local function emit(kind, user, pass, extra, correlation)
  local h = redis.sha1hex(kind .. ':' .. event .. ':' .. user .. ':' .. pass)
  local id = h:sub(1, 8) .. '-' .. h:sub(9, 12) .. '-4' .. h:sub(14, 16) .. '-a' .. h:sub(18, 20)
    .. '-' .. h:sub(21, 32)
  local data = {event_id = event, user_id = user, pass_id = pass}
  for k, v in pairs(extra) do data[k] = v end
  redis.call('XADD', OUTBOX, '*', 'envelope', cjson.encode({
    event_id = id, type = kind, schema_version = 1, occurred_at = iso(now),
    producer = 'queue-service', correlation_id = correlation, data = data}))
end

local function meta()
  local flat, m = redis.call('HGETALL', META), {}
  for i = 1, #flat, 2 do m[flat[i]] = flat[i + 1] end
  return m
end

local function terminal(m)
  return m.sale_status == 'CANCELLED' or m.sale_status == 'CLOSED'
end

-- The state is computed: there are no timers that could be lost.
local function state(m)
  if not m.capacity then return 'UNKNOWN' end
  if terminal(m) then return 'CLOSED' end
  if now < tonumber(m.sale_at) - tonumber(m.opens_before) then return 'CLOSED' end
  if m.sold_out == '1' then return 'SOLD_OUT' end
  if m.sale_status == 'PAUSED' then return 'PAUSED' end
  if m.sale_status == 'ON_SALE' and now >= tonumber(m.sale_at) then return 'ADMITTING' end
  return 'OPEN'
end

local function recent()
  redis.call('ZREMRANGEBYSCORE', RECENT, '-inf', now - 1000)
  return redis.call('ZCARD', RECENT)
end

-- Admits from the front: min(tokens, rate - admitted in the last second, cap - active passes) (D3).
-- The bucket spreads; the sliding window prevents exceeding the rate in any second.
local function admit(m, passes, inactivity, grace, correlation)
  local rate, cap = tonumber(m.rate), tonumber(m.cap)
  local burst = math.max(1, rate * BURST_SEC)
  local tokens = burst
  if m.tokens then
    local dt = math.max(0, now - tonumber(m.tokens_at))
    tokens = math.min(burst, tonumber(m.tokens) + dt * rate / 1000)
  end
  local n = math.min(math.floor(tokens), rate - recent(),
    cap - redis.call('SCARD', ADMITTED), #passes)
  if n < 1 then return 0 end
  local front = redis.call('ZPOPMIN', WAITING, n)
  local done = 0
  for i = 1, #front, 2 do
    local user = front[i]
    done = done + 1
    local expires = now + inactivity
    redis.call('HSET', entry_key(user), 'status', 'ADMITTED', 'pass_id', passes[done],
      'admitted_at', now, 'inactive_expires_at', expires)
    redis.call('SADD', ADMITTED, user)
    redis.call('ZADD', INACTIVE, expires + grace, user)
    redis.call('ZADD', RECENT, now, passes[done])
    emit('admission.granted', user, passes[done], {inactive_expires_at = iso(expires)}, correlation)
  end
  if done > 0 then
    redis.call('HSET', META, 'tokens', string.format('%.6f', tokens - done), 'tokens_at', now)
  end
  return done
end

-- Final state. There is an admission.ended only if the entry had a valid pass.
local function finish(user, status, reason, correlation)
  local key = entry_key(user)
  local old = redis.call('HMGET', key, 'status', 'pass_id')
  redis.call('ZREM', WAITING, user)
  redis.call('SREM', ADMITTED, user)
  redis.call('ZREM', INACTIVE, user)
  redis.call('HSET', key, 'status', status, 'ended_at', now, 'ended_reason', reason)
  redis.call('EXPIRE', key, ENTRY_TTL_SEC)
  if old[1] == 'ADMITTED' then
    if reason == 'INACTIVE' then
      redis.call('SET', expired_key(old[2]), 1, 'EX', ENTRY_TTL_SEC)
    end
    emit('admission.ended', user, old[2], {reason = reason}, correlation)
  end
end
