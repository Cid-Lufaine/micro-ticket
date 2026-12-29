from prometheus_client import Counter, Gauge

HOLDS = Counter("holds_created_total", "Holds created", ["event_id"])
CLOSED = Counter("holds_closed_total", "Holds ended", ["event_id", "reason"])
ATTEMPTS_EXHAUSTED = Counter("attempts_exhausted_total", "Passes with every attempt used",
                             ["event_id"])
UNCERTAIN = Counter("orders_uncertain_total", "Checkouts without a final result")
REFUNDS = Counter("late_payment_refunds_total", "Late payment refunds completed")
BREAKER_STATE = Gauge("breaker_state", "Circuit breaker towards payment: 0 closed, 1 probing, 2 open")
# Several instances read the same database: in the dashboard, max() and not sum().
HOLDS_ACTIVE = Gauge("holds_active", "ACTIVE or PAYING holds", ["event_id"])
SEATS_SOLD = Gauge("seats_sold", "Seats sold", ["event_id"])
REFUNDS_PENDING = Gauge("late_payment_refunds_pending", "Refunds requested and not confirmed")
