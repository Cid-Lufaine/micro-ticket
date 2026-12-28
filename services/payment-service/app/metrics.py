from prometheus_client import Counter, Histogram

PAYMENTS = Counter("payments_total", "Cobros con resultado definitivo", ["status", "failure_code"])
REFUNDS = Counter("refunds_total", "Reembolsos realizados")
PSP = Histogram("psp_request_duration_seconds", "Latencia de psp-sim", ["result"],
                buckets=(.05, .1, .2, .3, .4, .5, .6, .8, 1, 1.5))
