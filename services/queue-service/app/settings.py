from pydantic import Field

from ticketguard_common.settings import BrokerSettings, CommonSettings


class Settings(CommonSettings, BrokerSettings):
    service_name: str = "queue-service"
    redis_url: str
    redis_max_connections: int = Field(default=50, ge=1)
    queue_opens_before_sale_min: int = Field(default=15, ge=0)
    admission_rate_per_sec: int = Field(default=50, ge=1, le=1000)
    admission_cap_active_passes: int = Field(default=1000, ge=1)
    inactivity_limit_sec: float = Field(default=600, gt=0)
    inactivity_grace_sec: float = Field(default=30, ge=0)
    max_failed_attempts: int = Field(default=3, ge=1)
    admission_tick_sec: float = Field(default=0.1, gt=0)
    admission_lock_ttl_sec: float = Field(default=3, gt=0)
