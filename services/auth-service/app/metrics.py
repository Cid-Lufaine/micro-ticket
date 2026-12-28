from prometheus_client import Counter, Histogram

LOGINS = Counter("auth_logins_total", "Inicios de sesión por resultado", ["result"])
REGISTRATIONS = Counter("auth_registrations_total", "Cuentas creadas")
REFRESHES = Counter("auth_refreshes_total", "Renovaciones por resultado", ["result"])
LIMITED = Counter("auth_rate_limited_total", "Peticiones rechazadas con 429", ["operation"])
HASH = Histogram("auth_password_hash_seconds", "Duración de un hash o verificación Argon2id",
                 buckets=(.01, .02, .03, .05, .075, .1, .15, .2, .3, .5, 1))
