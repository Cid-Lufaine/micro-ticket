from pydantic import Field

from ticketguard_common.settings import BrokerSettings, CommonSettings


class Settings(CommonSettings, BrokerSettings):
    service_name: str = "catalog-service"
    database_url: str
    redis_url: str  # redis-cache: disposable availability copy (SAD 2.2)
    db_pool_api: int = Field(default=10, ge=1)
    db_pool_background: int = Field(default=3, ge=1)
    redis_timeout_sec: float = Field(default=0.2, gt=0)
