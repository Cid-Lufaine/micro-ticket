-- ARGV: evento, usuario, entry_id, correlation_id
local user = ARGV[2]
local e = redis.call('HMGET', entry_key(user), 'entry_id', 'status')
if e[1] ~= ARGV[3] then return 'NOT_FOUND' end
if e[2] == 'WAITING' then
  finish(user, 'LEFT', 'LEFT', ARGV[4])
elseif e[2] == 'ADMITTED' then
  finish(user, 'DONE', 'LEFT', ARGV[4])
end
return 'OK'
