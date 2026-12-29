import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.dependencies import get_current_user, get_regular_user
from app.schemas.profile import (
    FriendRequestCreate,
    FriendRequestResponse,
    FriendshipResponse,
    PaginatedFriendRequests,
    PaginatedFriendships,
    ProfileResponse,
    ProfileUpdateRequest,
)
from app.services import friend_service, profile_service
from app.settings import settings
from ticketguard_common.errors import ProblemError

router = APIRouter(tags=["profile"])


def _problem(status_code: int, code: str, detail: str, request: Request | None = None) -> ProblemError:
    """application/problem+json with a stable code (RFC 9457)."""
    return ProblemError(status_code, code, code.replace("_", " ").capitalize(), detail)


# ── GET /v1/profile/me ────────────────────────────────────────────────────────

@router.get("/v1/profile/me", response_model=ProfileResponse)
async def get_my_profile(
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    profile = await profile_service.get_profile(db, current_user["user_id"])
    if not profile:
        raise _problem(404, "profile_not_found",
                       "Profile not found — it may still be processing after registration.",
                       request)
    return ProfileResponse.model_validate(profile)


# ── PATCH /v1/profile/me ──────────────────────────────────────────────────────

@router.patch("/v1/profile/me", response_model=ProfileResponse)
async def update_my_profile(
    body: ProfileUpdateRequest,
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        profile = await profile_service.update_profile(
            db, current_user["user_id"], body.name, body.phone, body.city
        )
    except ValueError:
        raise _problem(404, "profile_not_found", "Profile not found.", request)
    return ProfileResponse.model_validate(profile)


# ── GET /v1/friends ───────────────────────────────────────────────────────────

@router.get("/v1/friends", response_model=PaginatedFriendships)
async def list_friends(
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    current_user: dict = Depends(get_regular_user),
    db: AsyncSession = Depends(get_db),
):
    items, next_cursor = await friend_service.list_friends(
        db, current_user["user_id"], limit, cursor
    )
    return PaginatedFriendships(
        items=[FriendshipResponse(**item) for item in items],
        next_cursor=next_cursor,
    )


# ── GET /v1/friends/requests ──────────────────────────────────────────────────

@router.get("/v1/friends/requests", response_model=PaginatedFriendRequests)
async def list_friend_requests(
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    current_user: dict = Depends(get_regular_user),
    db: AsyncSession = Depends(get_db),
):
    items, next_cursor = await friend_service.list_received_requests(
        db, current_user["user_id"], limit, cursor
    )
    sent_today = await friend_service.daily_requests_sent(db, current_user["user_id"])
    return PaginatedFriendRequests(
        items=[FriendRequestResponse(**r) for r in items],
        next_cursor=next_cursor,
        daily_sent=sent_today,
        daily_limit=settings.friend_requests_daily_limit,
    )


# ── POST /v1/friends/requests ─────────────────────────────────────────────────

@router.post("/v1/friends/requests", status_code=status.HTTP_202_ACCEPTED)
async def send_friend_request(
    body: FriendRequestCreate,
    request: Request,
    current_user: dict = Depends(get_regular_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        sent_today = await friend_service.request_friendship(
            db, current_user["user_id"], body.email
        )
    except ValueError as exc:
        code = str(exc)
        if code == "friend_limit_reached":
            raise _problem(409, "friend_limit_reached",
                           "You have reached the maximum of 50 friends.", request)
        if code == "daily_request_limit_reached":
            raise ProblemError(
                429,
                "daily_request_limit_reached",
                "Daily limit reached",
                f"You can send at most {settings.friend_requests_daily_limit} friend requests per 24 hours.",
                retry_after=3600,
            )
        raise
    # Zero-leakage neutral response: never confirms whether the email exists, received, or rejected.
    return {
        "message": "Request processed.",
        "daily_sent": sent_today,
        "daily_limit": settings.friend_requests_daily_limit,
    }


# ── POST /v1/friends/requests/{id}:accept ────────────────────────────────────

@router.post("/v1/friends/requests/{request_id}:accept", response_model=FriendshipResponse)
async def accept_friend_request(
    request_id: uuid.UUID,
    request: Request,
    current_user: dict = Depends(get_regular_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        friendship = await friend_service.accept_request(
            db, request_id, current_user["user_id"]
        )
    except ValueError as exc:
        code = str(exc)
        if code == "friend_limit_reached":
            raise _problem(409, "friend_limit_reached",
                           "Friend limit reached on one or both sides.", request)
        raise _problem(404, "not_found", "Friend request not found.", request)

    # Build response (fetch friend profile)
    friend_id = (
        friendship.user_b_id
        if friendship.user_a_id == current_user["user_id"]
        else friendship.user_a_id
    )
    friend_profile = await profile_service.get_profile(db, friend_id)
    return FriendshipResponse(
        friendship_id=friendship.friendship_id,
        friend_id=friend_id,
        friend_email=friend_profile.email if friend_profile else "",
        friend_name=friend_profile.name if friend_profile else None,
        since=friendship.since,
    )


# ── POST /v1/friends/requests/{id}:reject ────────────────────────────────────

@router.post("/v1/friends/requests/{request_id}:reject", status_code=status.HTTP_204_NO_CONTENT)
async def reject_friend_request(
    request_id: uuid.UUID,
    request: Request,
    current_user: dict = Depends(get_regular_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await friend_service.reject_request(db, request_id, current_user["user_id"])
    except ValueError:
        raise _problem(404, "not_found", "Friend request not found.", request)


# ── DELETE /v1/friends/{userId} ───────────────────────────────────────────────

@router.delete("/v1/friends/{friend_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_friend(
    friend_id: uuid.UUID,
    request: Request,
    current_user: dict = Depends(get_regular_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await friend_service.remove_friendship(db, current_user["user_id"], friend_id)
    except ValueError:
        raise _problem(404, "not_found", "Friendship not found.", request)
