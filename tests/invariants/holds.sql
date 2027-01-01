-- Invariants of the sale (SAD 2.3). Each row returned is a violation.
-- Margin of M8 for what has expired: 15 s.
-- A cancelled ticket (UC14, R12) takes its seat out of the live reservation: the seat is FREE again and the
-- holder's claim is gone, while the reservation stays CONFIRMED.
WITH live AS (
    SELECT r.id, r.status, rs.event_id, rs.seat_id, rs.beneficiary_id
    FROM reservations r JOIN reservation_seats rs ON rs.reservation_id = r.id
    WHERE r.status IN ('ACTIVE','PAYING','CONFIRMED')
      AND NOT EXISTS (SELECT 1 FROM orders o JOIN tickets t ON t.order_id = o.id
                      WHERE o.reservation_id = r.id AND t.seat_id = rs.seat_id AND t.status = 'CANCELLED')
)
SELECT 'I1 seat in more than one live reservation' AS violation, event_id, seat_id AS detail
    FROM live GROUP BY 2, 3 HAVING count(*) > 1
UNION ALL
SELECT 'I1 seat not free without a live reservation', s.event_id, s.seat_id
    FROM seats s LEFT JOIN live l USING (event_id, seat_id) WHERE s.status <> 'FREE' AND l.id IS NULL
UNION ALL
SELECT 'I1 live reservation with its seat in another state', s.event_id, s.seat_id
    FROM seats s JOIN live l USING (event_id, seat_id)
    WHERE s.status <> CASE l.status WHEN 'CONFIRMED' THEN 'SOLD' ELSE 'HELD' END
UNION ALL
SELECT 'I2 person with more than one seat', event_id, beneficiary_id::text
    FROM live GROUP BY 2, 3 HAVING count(*) > 1
UNION ALL
SELECT 'I2 claims do not match the live reservations', coalesce(c.event_id, l.event_id),
       coalesce(c.user_id, l.beneficiary_id)::text
    FROM claims c FULL JOIN live l ON (c.event_id, c.user_id, c.reservation_id)
        = (l.event_id, l.beneficiary_id, l.id)
    WHERE c.user_id IS NULL OR l.id IS NULL
UNION ALL
SELECT 'I3 buyer with more than one live reservation', event_id, buyer_id::text
    FROM reservations WHERE status IN ('ACTIVE','PAYING','CONFIRMED') AND active_buyer
    GROUP BY 2, 3 HAVING count(*) > 1
UNION ALL
SELECT 'R7 more than 6 seats in a reservation', event_id, id::text
    FROM live GROUP BY 2, 3 HAVING count(*) > 6
UNION ALL
SELECT 'R10 more than 3 attempts in a pass', event_id, user_id::text FROM attempts WHERE count > 3
UNION ALL
SELECT 'R10 attempts different from the closings that count', r.event_id, r.buyer_id::text
    -- Without close_reason: cancellations before migration 0003.
    FROM (SELECT event_id, buyer_id, pass_id, count(*) FILTER (
              WHERE close_reason IN ('EXPIRED','CANCELLED_BY_USER','PAYMENT_DECLINED')) AS minimum,
              count(*) FILTER (WHERE status = 'CANCELLED' AND close_reason IS NULL) AS unknown
          FROM reservations GROUP BY 1, 2, 3) r
    LEFT JOIN attempts a ON (a.event_id, a.user_id, a.pass_id) = (r.event_id, r.buyer_id, r.pass_id)
    WHERE coalesce(a.count, 0) NOT BETWEEN r.minimum AND r.minimum + r.unknown
UNION ALL
SELECT 'M8 hold not freed 15 s after expiring', event_id, id::text
    FROM reservations
    WHERE status IN ('ACTIVE','PAYING') AND expires_at < clock_timestamp() - interval '15 s'
UNION ALL
SELECT 'I1 SOLD seat without exactly one ticket, or ticket without a SOLD seat', s.event_id, s.seat_id
    FROM seats s LEFT JOIN tickets t
    ON (t.event_id, t.seat_id) = (s.event_id, s.seat_id) AND t.status = 'ISSUED'
    GROUP BY s.event_id, s.seat_id
    HAVING count(t.id) <> CASE s.status WHEN 'SOLD' THEN 1 ELSE 0 END
UNION ALL
SELECT 'I2 person with more than one ticket in the event', event_id, holder_id::text
    FROM tickets WHERE status = 'ISSUED' GROUP BY 2, 3 HAVING count(*) > 1
UNION ALL
SELECT 'I4 tickets of an order different from its seats (0 if not PAID)', o.event_id, o.id::text
    FROM orders o LEFT JOIN tickets t ON t.order_id = o.id GROUP BY o.id
    HAVING count(t.id) <> CASE o.status WHEN 'PAID' THEN
        (SELECT count(*) FROM reservation_seats rs WHERE rs.reservation_id = o.reservation_id)
        ELSE 0 END
UNION ALL
SELECT 'R11 order and reservation in incompatible states', r.event_id, r.id::text
    FROM reservations r LEFT JOIN orders o ON o.reservation_id = r.id
    WHERE (r.status = 'PAYING') <> (coalesce(o.status, '') IN ('PENDING_PAYMENT','PAYMENT_UNCERTAIN'))
       OR (r.status = 'CONFIRMED') <> (coalesce(o.status, '') = 'PAID')
       OR (r.status = 'PAYMENT_DECLINED') <> (coalesce(o.status, '') = 'PAYMENT_FAILED')
UNION ALL
SELECT 'I5 not exactly one hold.closed per ended reservation', r.event_id, r.id::text
    FROM reservations r LEFT JOIN outbox x ON x.type = 'hold.closed'
        AND x.envelope->'data'->>'hold_id' = r.id::text
    GROUP BY r.id HAVING count(x.id) <> CASE WHEN r.status IN ('ACTIVE','PAYING') THEN 0 ELSE 1 END;
