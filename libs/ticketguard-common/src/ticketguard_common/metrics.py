from prometheus_client import Counter, Gauge, Histogram

HTTP_DURATION = Histogram(
    "http_request_duration_seconds", "Latencia por ruta", ["service", "method", "route", "status"],
    buckets=(.005, .01, .025, .05, .1, .2, .3, .4, .6, .8, 1, 1.5, 2, 3, 5, 10))
OUTBOX_LAG = Gauge("outbox_lag", "Antigüedad en segundos del mensaje pendiente más viejo", ["service"])
OUTBOX_PUBLISHED = Counter("outbox_published_total", "Mensajes publicados", ["service"])
MESSAGES = Counter("messages_total", "Mensajes consumidos por resultado", ["queue", "type", "result"])
DLQ_DEPTH = Gauge("dlq_depth", "Mensajes en la cola de descartes", ["queue"])
