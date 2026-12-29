# Design — Phase 3: checkout, payment and confirmation

## Checkout (`checkout.py`)

```
TX 1   key → pass → validate → breaker → reservation ACTIVE→PAYING + order PENDING_PAYMENT
HTTP   POST /internal/v1/payments, key = order_id (1.2 s per attempt, IMP-25; retries after 200 and 400 ms)
TX 2   settle() or PAYMENT_UNCERTAIN + idempotent answer
```

No transaction stays open during the charge. The answer is derived from the stored state: 200 only if the order is already
PAID. If TX 2 fails, it answers 202 and `payment.completed` or the reconciler settles it.

## Confirmation transaction (`settlement.settle`)

A single path with three triggers: synchronous answer, `payment.completed` and reconciler.

1. `SELECT admissions FOR NO KEY UPDATE` (same lock order as Phase 2).
2. **Gate (I5):** `UPDATE reservations ... WHERE status = 'PAYING'`. 0 rows: someone else decided.
3. The order changes in the same transaction; if it does not match the reservation, everything is undone.
4. SUCCEEDED: seats HELD→SOLD, one ticket per beneficiary (partial unique index per seat), `ticket.issued`,
   `hold.closed (PAID)`, `availability_changes`. The claims are kept.
   FAILED: `closing.release`, the same path as cancelling or expiring.
5. SUCCEEDED without passing the gate: if the order is PAID it is the second notice (I4); if it was closed without a sale,
   `refund_status = REQUESTED` is noted in that transaction and a task calls `refunds` until it is confirmed.

Lock order: key → pass → reservation → order → claims → seats.

## Circuit breaker (`breaker.py`)

In memory, one per instance. 5 failures in 10 s open it for 30 s; then a single probe.

- It counts **one failure per checkout** without a final result (S2 step 3), not per attempt. PENDING and `psp_timeout` count
  too. A decline is a normal answer.
- It is consulted before moving to PAYING: with the breaker open, `503 payment_unavailable` and the hold stays ACTIVE.
- A probe that never gets to call gives its turn back.

## Reconciler (`reconciler.py`), in the worker since M16

| Task | Every | What it does |
|---|---|---|
| `check` | 10 s per order | Query by key. 404 → PAYMENT_FAILED. Picks up orphan PENDING_PAYMENT orders |
| `expire` | 0.5 s | Deadline passed → EXPIRED_UNPAID. Separate so that a slow payment does not delay it (M12) |
| `refund` | 1 s | Carries out the refunds noted; retries after 5 s |

Rows are taken with `SKIP LOCKED` and a due time (`next_check_at`); the HTTP call is outside the transaction.

## payment-service and psp-sim

- `payments.order_id` is unique; the PENDING row is committed before calling the provider. The payment method is not stored:
  only the hash of the body.
- Timeout of 1 s: no answer → PENDING (it may have been charged); 503 or connection refused → FAILED `psp_timeout` (not
  charged). A task asks about the PENDING ones with `GET /psp/charges/{reference}`.
- PENDING→final is a conditional UPDATE with `payment.completed` in the outbox.
- psp-sim fixes delay and result when the charge arrives, and the charge goes on even if the client hangs up.

## Check of H3

`bash scripts/verify_h3.sh`: black box through api-gateway with the real 120 s; stops and starts payment-service.
