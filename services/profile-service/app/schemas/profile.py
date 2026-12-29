from datetime import datetime
from uuid import UUID

from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field

# Same rule and normalisation as auth-service: an address auth accepts must be reachable here too.
Email = Annotated[str, Field(min_length=3, max_length=254, pattern=r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$"),
                  AfterValidator(lambda v: v.strip().lower())]


class ProfileResponse(BaseModel):
    user_id: UUID
    email: str
    name: str | None
    phone: str | None
    city: str | None

    model_config = {"from_attributes": True}


class ProfileUpdateRequest(BaseModel):
    name: str | None = None
    phone: str | None = None
    city: str | None = None


class FriendRequestCreate(BaseModel):
    email: Email


class FriendRequestResponse(BaseModel):
    request_id: UUID
    sender_id: UUID
    sender_email: str | None = None
    sender_name: str | None = None
    recipient_email: str
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class FriendshipResponse(BaseModel):
    friendship_id: UUID
    friend_id: UUID
    friend_email: str
    friend_name: str | None
    since: datetime

    model_config = {"from_attributes": True}


class PaginatedFriendships(BaseModel):
    items: list[FriendshipResponse]
    next_cursor: str | None


class PaginatedFriendRequests(BaseModel):
    items: list[FriendRequestResponse]
    next_cursor: str | None
    daily_sent: int = 0
    daily_limit: int = 5
