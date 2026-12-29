from pydantic import Field

from ticketguard_common.settings import BrokerSettings, CommonSettings


class Settings(CommonSettings, BrokerSettings):
    service_name: str = "profile-service"
    database_url: str
    db_pool_api: int = Field(default=10, ge=1)
    db_pool_background: int = Field(default=3, ge=1)
    friend_limit: int = Field(default=50, ge=1)  # R4
    friend_request_expire_days: int = Field(default=7, ge=1)
    friend_requests_daily_limit: int = Field(default=5, ge=1)


settings = Settings()
