from pydantic_settings import BaseSettings


class CommonSettings(BaseSettings):
    """Variables de entorno comunes; cada servicio hereda y añade las suyas."""

    service_name: str
    log_level: str = "INFO"


class BrokerSettings(BaseSettings):
    rabbitmq_url: str
    outbox_interval_sec: float = 0.2
