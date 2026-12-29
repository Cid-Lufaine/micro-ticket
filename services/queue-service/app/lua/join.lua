-- ARGV: event, user, entry_id, pass, inactivity_ms, margin_ms, correlation_id
local user = ARGV[2]
local key = entry_key(user)
local m = meta()
local function view(code)
  return {code, redis.call('ZRANK', WAITING, user) or -1, m.rate or '1', redis.call('HGETALL', key)}
end
local current = redis.call('HGET', key, 'status')
if current == 'WAITING' or current == 'ADMITTED' then return view('EXISTING') end
if redis.call('SISMEMBER', P .. 'buyers', user) == 1 then return {'ALREADY_PURCHASED'} end
local st = state(m)
if st == 'UNKNOWN' then return {'NOT_FOUND'} end
if st == 'CLOSED' then return {'NOT_OPEN'} end
if st == 'SOLD_OUT' then return {'SOLD_OUT'} end
local waiting = redis.call('ZCARD', WAITING)
if waiting + redis.call('SCARD', ADMITTED) >= tonumber(m.max_entries) then return {'FULL'} end
-- New entry at the end, also from a final state (D5).
local seq = redis.call('HINCRBY', META, 'seq', 1)
redis.call('DEL', key)
redis.call('HSET', key, 'entry_id', ARGV[3], 'status', 'WAITING', 'seq', seq,
  'initial_position', waiting + 1, 'joined_at', now)
redis.call('ZADD', WAITING, seq, user)
if waiting == 0 and st == 'ADMITTING' then
  admit(m, {ARGV[4]}, tonumber(ARGV[5]), tonumber(ARGV[6]), ARGV[7])
end
return view('CREATED')
