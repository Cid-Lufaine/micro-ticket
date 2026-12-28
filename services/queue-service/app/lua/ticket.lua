-- ARGV: evento, titular, pagador, ticket_id, seat_id
-- Para avisar en la fila: quién recibió un ticket (y de quién) y quién ya compró en el evento (I3).
redis.call('HSET', P .. 'tickets', ARGV[2],
  cjson.encode({ticket_id = ARGV[4], seat_id = ARGV[5], payer_id = ARGV[3]}))
redis.call('SADD', P .. 'buyers', ARGV[3])
return 'APPLIED'
