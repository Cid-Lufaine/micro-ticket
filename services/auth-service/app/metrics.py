from prometheus_client import Counter, Histogram

LOGINS = Counter("auth_logins_total", "Logins by result", ["result"])
REGISTRATIONS = Counter("auth_registrations_total", "Accounts created")
REFRESHES = Counter("auth_refreshes_total", "Renewals by result", ["result"])
LIMITED = Counter("auth_rate_limited_total", "Requests rejected with 429", ["operation"])
HASH = Histogram("auth_password_hash_seconds", "Duration of an Argon2id hash or verification",
                 buckets=(.01, .02, .03, .05, .075, .1, .15, .2, .3, .5, 1))
