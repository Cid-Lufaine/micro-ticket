from pydantic_settings import BaseSettings


class CommonSettings(BaseSettings):
    """Common environment variables; each service inherits them and adds its own."""

    service_name: str
    log_level: str = "INFO"


class BrokerSettings(BaseSettings):
    rabbitmq_url: str
    outbox_interval_sec: float = 0.2
