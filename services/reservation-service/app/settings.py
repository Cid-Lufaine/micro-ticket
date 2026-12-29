from typing import Literal

from pydantic import Field

from ticketguard_common.settings import BrokerSettings, CommonSettings


class Settings(CommonSettings, BrokerSettings):
    service_name: str = "reservation-service"
    # api: only HTTP. worker: only the consumer and the background loops. all: both in one process.
    role: Literal["all", "api", "worker"] = "all"
    database_url: str
    service_token_secret: str
    # 20 connections per instance in total (SAD 4.4).
    db_pool_api: int = Field(default=15, ge=1)
    db_pool_background: int = Field(default=5, ge=1)
    hold_duration_sec: float = Field(default=600, gt=0)
    max_failed_attempts: int = Field(default=3, ge=1)
    max_seats_per_hold: int = Field(default=6, ge=1)
    expiry_sweep_interval_sec: float = Field(default=5, gt=0, le=5)  # M8
    availability_interval_sec: float = Field(default=1, gt=0)
    # A quiet zone is announced again this often, so that catalog can tell "no changes" from "no news" (30 s, S4).
    availability_refresh_sec: float = Field(default=10, gt=0, le=20)
    seat_map_cache_sec: float = Field(default=1, ge=0)  # IMP-46
    # Payment (R9, S2, SAD 4.4)
    payment_url: str = "http://payment-service:8000"
    payment_timeout_sec: float = Field(default=1.2, gt=0)  # IMP-25
    payment_retry_delays_sec: tuple[float, ...] = (0.2, 0.4)
    breaker_failures: int = Field(default=5, ge=1)
    breaker_window_sec: float = Field(default=10, gt=0)
    breaker_open_sec: float = Field(default=30, gt=0)
    hold_paying_extension_sec: float = Field(default=120, gt=2, le=120)
    # The internal deadline ends earlier, so that the closing falls within the 120 s (M12).
    paying_margin_sec: float = Field(default=2, ge=0, le=2)
    reconcile_interval_sec: float = Field(default=10, gt=0)
    paying_expiry_interval_sec: float = Field(default=0.5, gt=0)
    refund_retry_sec: float = Field(default=5, gt=0)
