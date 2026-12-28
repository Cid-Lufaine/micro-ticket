import hashlib
import json
import logging
import sys
from datetime import UTC, datetime

from .context import correlation_id

_EXTRAS = (
    "event_id", "hold_id", "order_id", "message_id", "message_type", "user_hash",
    "method", "route", "status", "duration_ms", "queue", "retry",
)


def user_hash(user_id: str) -> str:
    """Los logs nunca llevan el user_id en claro (SAD 4.6)."""
    return hashlib.sha256(str(user_id).encode()).hexdigest()[:16]


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "service": self.service,
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": correlation_id.get() or None,
        }
        for key in _EXTRAS:
            if key in record.__dict__:
                entry[key] = record.__dict__[key]
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(service: str, level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True  # lo sustituye el log del middleware
    for noisy in ("aiormq", "aio_pika"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
