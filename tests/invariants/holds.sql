-- Invariantes de la venta (SAD 2.3). Cada fila devuelta es una violación.
-- Margen de M8 para lo vencido: 15 s.
-- A cancelled ticket (UC14, R12) takes its seat out of the live reservation: the seat is FREE again and the
-- holder's claim is gone, while the reservation stays CONFIRMED.
WITH live AS (
    SELECT r.id, r.status, rs.event_id, rs.seat_id, rs.beneficiary_id
    FROM reservations r JOIN reservation_seats rs ON rs.reservation_id = r.id
    WHERE r.status IN ('ACTIVE','PAYING','CONFIRMED')
      AND NOT EXISTS (SELECT 1 FROM orders o JOIN tickets t ON t.order_id = o.id
                      WHERE o.reservation_id = r.id AND t.seat_id = rs.seat_id AND t.status = 'CANCELLED')
)
SELECT 'I1 asiento en más de una reserva viva' AS violacion, event_id, seat_id AS detalle
    FROM live GROUP BY 2, 3 HAVING count(*) > 1
UNION ALL
SELECT 'I1 asiento no libre sin reserva viva', s.event_id, s.seat_id
    FROM seats s LEFT JOIN live l USING (event_id, seat_id) WHERE s.status <> 'FREE' AND l.id IS NULL
UNION ALL
SELECT 'I1 reserva viva con su asiento en otro estado', s.event_id, s.seat_id
    FROM seats s JOIN live l USING (event_id, seat_id)
    WHERE s.status <> CASE l.status WHEN 'CONFIRMED' THEN 'SOLD' ELSE 'HELD' END
UNION ALL
SELECT 'I2 persona con más de un asiento', event_id, beneficiary_id::text
    FROM live GROUP BY 2, 3 HAVING count(*) > 1
UNION ALL
SELECT 'I2 claims no coincide con las reservas vivas', coalesce(c.event_id, l.event_id),
       coalesce(c.user_id, l.beneficiary_id)::text
    FROM claims c FULL JOIN live l ON (c.event_id, c.user_id, c.reservation_id)
        = (l.event_id, l.beneficiary_id, l.id)
    WHERE c.user_id IS NULL OR l.id IS NULL
UNION ALL
SELECT 'I3 comprador con más de una reserva viva', event_id, buyer_id::text
    FROM reservations WHERE status IN ('ACTIVE','PAYING','CONFIRMED')
    GROUP BY 2, 3 HAVING count(*) > 1
UNION ALL
SELECT 'R7 más de 6 asientos en una reserva', event_id, id::text
    FROM live GROUP BY 2, 3 HAVING count(*) > 6
UNION ALL
SELECT 'R10 más de 3 intentos en un pase', event_id, user_id::text FROM attempts WHERE count > 3
UNION ALL
SELECT 'R10 intentos distintos de los cierres que cuentan', r.event_id, r.buyer_id::text
    -- Sin close_reason: cancelaciones anteriores a la migración 0003.
    FROM (SELECT event_id, buyer_id, pass_id, count(*) FILTER (
              WHERE close_reason IN ('EXPIRED','CANCELLED_BY_USER','PAYMENT_DECLINED')) AS minimum,
              count(*) FILTER (WHERE status = 'CANCELLED' AND close_reason IS NULL) AS unknown
          FROM reservations GROUP BY 1, 2, 3) r
    LEFT JOIN attempts a ON (a.event_id, a.user_id, a.pass_id) = (r.event_id, r.buyer_id, r.pass_id)
    WHERE coalesce(a.count, 0) NOT BETWEEN r.minimum AND r.minimum + r.unknown
UNION ALL
SELECT 'M8 retención sin liberar 15 s después de vencer', event_id, id::text
    FROM reservations
    WHERE status IN ('ACTIVE','PAYING') AND expires_at < clock_timestamp() - interval '15 s'
UNION ALL
SELECT 'I1 asiento SOLD sin exactamente un ticket, o ticket sin asiento SOLD', s.event_id, s.seat_id
    FROM seats s LEFT JOIN tickets t
    ON (t.event_id, t.seat_id) = (s.event_id, s.seat_id) AND t.status = 'ISSUED'
    GROUP BY s.event_id, s.seat_id
    HAVING count(t.id) <> CASE s.status WHEN 'SOLD' THEN 1 ELSE 0 END
UNION ALL
SELECT 'I2 persona con más de un ticket en el evento', event_id, holder_id::text
    FROM tickets WHERE status = 'ISSUED' GROUP BY 2, 3 HAVING count(*) > 1
UNION ALL
SELECT 'I4 tickets de una orden distintos de sus asientos (0 si no está PAID)', o.event_id, o.id::text
    FROM orders o LEFT JOIN tickets t ON t.order_id = o.id GROUP BY o.id
    HAVING count(t.id) <> CASE o.status WHEN 'PAID' THEN
        (SELECT count(*) FROM reservation_seats rs WHERE rs.reservation_id = o.reservation_id)
        ELSE 0 END
UNION ALL
SELECT 'R11 orden y reserva en estados incompatibles', r.event_id, r.id::text
    FROM reservations r LEFT JOIN orders o ON o.reservation_id = r.id
    WHERE (r.status = 'PAYING') <> (coalesce(o.status, '') IN ('PENDING_PAYMENT','PAYMENT_UNCERTAIN'))
       OR (r.status = 'CONFIRMED') <> (coalesce(o.status, '') = 'PAID')
       OR (r.status = 'PAYMENT_DECLINED') <> (coalesce(o.status, '') = 'PAYMENT_FAILED')
UNION ALL
SELECT 'I5 hold.closed distinto de uno por reserva terminada', r.event_id, r.id::text
    FROM reservations r LEFT JOIN outbox x ON x.type = 'hold.closed'
        AND x.envelope->'data'->>'hold_id' = r.id::text
    GROUP BY r.id HAVING count(x.id) <> CASE WHEN r.status IN ('ACTIVE','PAYING') THEN 0 ELSE 1 END;
