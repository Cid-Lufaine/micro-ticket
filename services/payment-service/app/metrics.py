from prometheus_client import Counter, Histogram

PAYMENTS = Counter("payments_total", "Charges with a final result", ["status", "failure_code"])
REFUNDS = Counter("refunds_total", "Refunds made")
PSP = Histogram("psp_request_duration_seconds", "Latency of psp-sim", ["result"],
                buckets=(.05, .1, .2, .3, .4, .5, .6, .8, 1, 1.5))
