import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import AwareDatetime, BaseModel, Field, field_serializer

from ..context import current_correlation_id


class Envelope(BaseModel):
    """Common envelope. Unknown fields are ignored (additive changes)."""

    event_id: uuid.UUID = Field(default_factory=uuid.uuid4)  # id of the MESSAGE
    type: str
    schema_version: int = Field(default=1, ge=1)
    occurred_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    producer: str
    correlation_id: str = Field(default_factory=current_correlation_id, min_length=1, max_length=128)
    data: dict[str, Any]

    @field_serializer("occurred_at")
    def _utc(self, value: datetime) -> str:
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
