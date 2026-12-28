from prometheus_client import Counter, Gauge

QUEUE_LENGTH = Gauge("queue_length", "Entradas en espera", ["event_id"])
ADMITTED_USERS = Gauge("admitted_users", "Pases activos", ["event_id"])
ADMISSION_RATE = Gauge("admission_rate_per_second", "Admitidos en el último segundo", ["event_id"])
ADMISSIONS = Counter("admissions_total", "Usuarios admitidos", ["event_id"])
QUEUE_FULL = Counter("queue_full_total", "Entradas rechazadas por fila llena", ["event_id"])
INACTIVE = Counter("admissions_inactive_total", "Pases vencidos por inactividad", ["event_id"])
LATE_HOLD_CREATED = Counter(
    "late_hold_created_total", "hold.created de un pase ya vencido por inactividad (D4b)",
    ["event_id"])
