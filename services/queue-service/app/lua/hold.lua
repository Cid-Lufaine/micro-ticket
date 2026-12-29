-- ARGV: event, user, pass_id, 'created'|'closed', reason, attempts, maximum, correlation_id
local user = ARGV[2]
local e = redis.call('HMGET', entry_key(user), 'status', 'pass_id')
-- D6: only the valid pass. The message is already in processed_messages.
if e[1] ~= 'ADMITTED' or e[2] ~= ARGV[3] then
  -- D4b: the broker was late by more than the margin; that hold does not count for the cap.
  if ARGV[4] == 'created' and redis.call('EXISTS', expired_key(ARGV[3])) == 1 then return 'LATE' end
  return 'IGNORED'
end
-- hold.closed also proves that there was a hold (it may overtake hold.created).
redis.call('HSET', entry_key(user), 'first_hold_seen', 1)
redis.call('ZREM', INACTIVE, user)
if ARGV[4] == 'closed' then
  if ARGV[5] == 'PAID' then
    finish(user, 'DONE', 'PAID', ARGV[8])
  elseif tonumber(ARGV[6]) >= tonumber(ARGV[7]) then
    finish(user, 'DONE', 'ATTEMPTS_EXHAUSTED', ARGV[8])
  end
end
return 'APPLIED'
