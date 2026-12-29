import re
import uuid
from contextvars import ContextVar

# The same value is X-Request-ID in HTTP and correlation_id in the messages.
correlation_id: ContextVar[str] = ContextVar("correlation_id", default="")

_VALID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


def accept_or_new(value: str | None) -> str:
    """Keeps a valid incoming identifier; otherwise creates one (avoids log injection)."""
    return value if value and _VALID.fullmatch(value) else str(uuid.uuid4())


def current_correlation_id() -> str:
    return correlation_id.get() or str(uuid.uuid4())
