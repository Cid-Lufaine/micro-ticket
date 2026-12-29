from prometheus_client import Counter, Gauge, Histogram

HTTP_DURATION = Histogram(
    "http_request_duration_seconds", "Latency by route", ["service", "method", "route", "status"],
    buckets=(.005, .01, .025, .05, .1, .2, .3, .4, .6, .8, 1, 1.5, 2, 3, 5, 10))
OUTBOX_LAG = Gauge("outbox_lag", "Age in seconds of the oldest pending message", ["service"])
OUTBOX_PUBLISHED = Counter("outbox_published_total", "Messages published", ["service"])
MESSAGES = Counter("messages_total", "Messages consumed by result", ["queue", "type", "result"])
DLQ_DEPTH = Gauge("dlq_depth", "Messages in the dead-letter queue", ["queue"])
