from prometheus_client import Counter, Gauge

QUEUE_LENGTH = Gauge("queue_length", "Entries waiting", ["event_id"])
ADMITTED_USERS = Gauge("admitted_users", "Active passes", ["event_id"])
ADMISSION_RATE = Gauge("admission_rate_per_second", "Admitted in the last second", ["event_id"])
ADMISSIONS = Counter("admissions_total", "Admitted users", ["event_id"])
QUEUE_FULL = Counter("queue_full_total", "Entries rejected because the queue is full", ["event_id"])
INACTIVE = Counter("admissions_inactive_total", "Passes expired by inactivity", ["event_id"])
LATE_HOLD_CREATED = Counter(
    "late_hold_created_total", "hold.created of a pass already expired by inactivity (D4b)",
    ["event_id"])
