from prometheus_client import Counter, Gauge

HOLDS = Counter("holds_created_total", "Retenciones creadas", ["event_id"])
CLOSED = Counter("holds_closed_total", "Retenciones terminadas", ["event_id", "reason"])
ATTEMPTS_EXHAUSTED = Counter("attempts_exhausted_total", "Pases con todos los intentos gastados",
                             ["event_id"])
UNCERTAIN = Counter("orders_uncertain_total", "Checkouts sin resultado definitivo")
REFUNDS = Counter("late_payment_refunds_total", "Reembolsos por pago tardío completados")
BREAKER_STATE = Gauge("breaker_state", "Circuit breaker hacia payment: 0 cerrado, 1 sonda, 2 abierto")
# Las dos instancias leen la misma base: en el panel, max() y no sum().
HOLDS_ACTIVE = Gauge("holds_active", "Retenciones ACTIVE o PAYING", ["event_id"])
SEATS_SOLD = Gauge("seats_sold", "Asientos vendidos", ["event_id"])
REFUNDS_PENDING = Gauge("late_payment_refunds_pending", "Reembolsos solicitados y sin confirmar")
