from pydantic import Field

from ticketguard_common.settings import BrokerSettings, CommonSettings


class Settings(CommonSettings, BrokerSettings):
    service_name: str = "auth-service"
    database_url: str
    service_token_secret: str
    db_pool_api: int = Field(default=10, ge=1)
    db_pool_background: int = Field(default=3, ge=1)
    issuer: str = "ticketguard-auth"
    access_ttl_sec: int = Field(default=900, ge=1)            # SAD 4.5: 15 min
    refresh_ttl_sec: int = Field(default=7 * 86_400, ge=1)    # 7 días
    reset_ttl_sec: int = Field(default=1800, ge=60)           # enlace de recuperación: 30 min
    public_url: str = "https://localhost"                     # para el enlace que se escribe en el log
    # Argon2id: mínimos de OWASP (m = 19 MiB, t = 2, p = 1); 8 a la vez caben en 384 MB.
    argon2_memory_kib: int = Field(default=19_456, ge=8)
    argon2_time_cost: int = Field(default=2, ge=1)
    argon2_parallelism: int = Field(default=1, ge=1)
    hash_concurrency: int = Field(default=8, ge=1)
    # Límites (429): por correo, ventana deslizante.
    login_failures_max: int = Field(default=5, ge=1)
    login_failures_window_sec: int = Field(default=900, ge=1)
    login_attempts_max: int = Field(default=30, ge=1)
    login_attempts_window_sec: int = Field(default=60, ge=1)
    reset_requests_max: int = Field(default=3, ge=1)
    reset_requests_window_sec: int = Field(default=3600, ge=1)
    cleanup_interval_sec: float = Field(default=3600, gt=0)
