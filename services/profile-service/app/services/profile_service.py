import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.profile import Profile
from ticketguard_common.messaging.consumer import PermanentError


async def get_profile(db: AsyncSession, user_id: uuid.UUID) -> Profile | None:
    return await db.get(Profile, user_id)


async def update_profile(
    db: AsyncSession,
    user_id: uuid.UUID,
    name: str | None,
    phone: str | None,
    city: str | None,
) -> Profile:
    profile = await db.get(Profile, user_id)
    if not profile:
        raise ValueError("not_found")

    if name is not None:
        profile.name = name
    if phone is not None:
        profile.phone = phone
    if city is not None:
        profile.city = city

    profile.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(profile)
    return profile


async def add_profile(db: AsyncSession, user_id: uuid.UUID, email: str) -> None:
    """Creates the profile and links pending friend requests sent to this email. Idempotent; no commit."""
    existing = await db.get(Profile, user_id)
    if existing:
        return

    profile = Profile(user_id=user_id, email=email)
    db.add(profile)

    # Link any pending friend requests addressed to this email
    from app.models.profile import FriendRequest
    pending = (
        await db.scalars(
            select(FriendRequest).where(
                FriendRequest.recipient_email == email,
                FriendRequest.recipient_id.is_(None),
                FriendRequest.status == "pending",
            )
        )
    ).all()
    for req in pending:
        req.recipient_id = user_id
    await db.flush()


async def create_profile_from_event(
    db: AsyncSession,
    user_id: uuid.UUID,
    email: str,
) -> None:
    """Idempotent."""
    await add_profile(db, user_id, email)
    await db.commit()


async def on_user_registered(session: AsyncSession, envelope) -> None:
    """user.registered consumer: runs in the transaction that records processed_messages."""
    data = envelope.data
    try:
        user_id, email = uuid.UUID(data["user_id"]), str(data["email"]).strip().lower()
    except (KeyError, ValueError, TypeError) as exc:
        raise PermanentError("invalid user.registered data") from exc
    await add_profile(session, user_id, email)
