import re
import uuid
from contextvars import ContextVar

# El mismo valor es X-Request-ID en HTTP y correlation_id en los mensajes.
correlation_id: ContextVar[str] = ContextVar("correlation_id", default="")

_VALID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


def accept_or_new(value: str | None) -> str:
    """Conserva un identificador entrante válido; si no, genera otro (evita inyección en logs)."""
    return value if value and _VALID.fullmatch(value) else str(uuid.uuid4())


def current_correlation_id() -> str:
    return correlation_id.get() or str(uuid.uuid4())
