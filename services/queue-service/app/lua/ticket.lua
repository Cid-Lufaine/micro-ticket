-- ARGV: event, holder, payer, ticket_id, seat_id
-- For the notices in the queue: who received a ticket (and from whom) and who already bought in the event (I3).
redis.call('HSET', P .. 'tickets', ARGV[2],
  cjson.encode({ticket_id = ARGV[4], seat_id = ARGV[5], payer_id = ARGV[3]}))
redis.call('SADD', P .. 'buyers', ARGV[3])
redis.call('HINCRBY', P .. 'buyer_tickets', ARGV[3], 1)
return 'APPLIED'
