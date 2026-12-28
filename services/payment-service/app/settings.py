from pydantic import Field

from ticketguard_common.settings import BrokerSettings, CommonSettings


class Settings(CommonSettings, BrokerSettings):
    service_name: str = "payment-service"
    database_url: str
    service_token_secret: str
    db_pool_api: int = Field(default=15, ge=1)
    db_pool_background: int = Field(default=5, ge=1)
    psp_url: str = "http://psp-sim:8000"
    psp_timeout_sec: float = Field(default=1.0, gt=0)  # SAD 4.4
    # Cobros PENDING: cada cuánto se pregunta a la pasarela y desde cuándo un 404 es definitivo.
    psp_resolve_interval_sec: float = Field(default=2, gt=0)
    psp_not_found_after_sec: float = Field(default=10, gt=0)
