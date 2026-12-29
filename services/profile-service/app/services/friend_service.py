import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.profile import FriendRequest, Friendship, Profile
from app.settings import settings
from ticketguard_common.errors import ProblemError
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

logger = logging.getLogger(__name__)


# ── helpers ───────────────────────────────────────────────────────────────────

def _ordered(a: uuid.UUID, b: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """Returns (smaller, larger) UUID pair for Friendship invariant."""
    return (a, b) if str(a) < str(b) else (b, a)


async def _friend_count(db: AsyncSession, user_id: uuid.UUID) -> int:
    result = await db.scalar(
        select(func.count()).where(
            or_(Friendship.user_a_id == user_id, Friendship.user_b_id == user_id)
        )
    )
    return result or 0


async def _friendship_exists(
    db: AsyncSession, user_id: uuid.UUID, other_id: uuid.UUID
) -> bool:
    a, b = _ordered(user_id, other_id)
    row = await db.scalar(
        select(Friendship).where(Friendship.user_a_id == a, Friendship.user_b_id == b)
    )
    return row is not None


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def encode_cursor(ts: datetime, item_id: uuid.UUID) -> str:
    """Encodes a composite keyset cursor (timestamp with microseconds + UUID)."""
    return f"{ts.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')}_{item_id}"


def decode_cursor(value: str) -> tuple[datetime, uuid.UUID]:
    """Decodes a composite keyset cursor or raises 422 invalid_cursor."""
    if len(value) > 100:
        raise ProblemError(422, "invalid_cursor", "Invalid cursor",
                           "The pagination cursor is malformed.")
    ts_raw, sep, id_raw = value.partition("_")
    if not sep:
        raise ProblemError(422, "invalid_cursor", "Invalid cursor",
                           "The pagination cursor is malformed.")
    try:
        ts = datetime.fromisoformat(ts_raw)
        item_id = uuid.UUID(id_raw)
    except ValueError as exc:
        raise ProblemError(422, "invalid_cursor", "Invalid cursor",
                           "The pagination cursor is malformed.") from exc
    if ts.tzinfo is None:
        raise ProblemError(422, "invalid_cursor", "Invalid cursor",
                           "The pagination cursor is malformed.")
    return ts, item_id


async def _publish(db: AsyncSession, type_: str, data: dict) -> None:
    """Outbox row in the same transaction as the change (contracts/events, envelope v1)."""
    await add_to_outbox(db, Envelope(type=type_, producer="profile-service", data=data))


# ── request friendship ────────────────────────────────────────────────────────

async def daily_requests_sent(db: AsyncSession, sender_id: uuid.UUID) -> int:
    """Counts all friend requests created by sender_id in the rolling last 24 hours."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    result = await db.scalar(
        select(func.count()).where(
            FriendRequest.sender_id == sender_id,
            FriendRequest.created_at >= cutoff,
        )
    )
    return int(result or 0)


async def request_friendship(
    db: AsyncSession, sender_id: uuid.UUID, recipient_email: str
) -> int:
    """R4 + anti-DoS + zero-leakage privacy:
    - Sender must have < 50 friends (R4).
    - Max `friend_requests_daily_limit` (5) requests per rolling 24 hours (429).
    - Max 1 request per recipient_email per rolling 24 hours regardless of status (pending/rejected/accepted/expired).
    - After those 24 hours asking again always counts, also when the old request is still unanswered (it is renewed):
      otherwise the count would tell a pending request from a rejected one.
    - Never reveals whether the target account exists, received the request, or rejected it.
    Returns the sender's updated daily_sent count.
    """
    normalized_email = recipient_email.strip().lower()

    # Serialize concurrent outgoing requests from the same sender to enforce the 5/day cap cleanly.
    await db.scalar(
        select(Profile).where(Profile.user_id == sender_id).with_for_update()
    )

    if await _friend_count(db, sender_id) >= settings.friend_limit:
        raise ValueError("friend_limit_reached")

    sent_today = await daily_requests_sent(db, sender_id)
    if sent_today >= settings.friend_requests_daily_limit:
        raise ValueError("daily_request_limit_reached")

    # Resolve recipient by email (may not have an account yet)
    recipient = await db.scalar(
        select(Profile).where(Profile.email == normalized_email)
    )
    recipient_id = recipient.user_id if recipient else None

    # Avoid self-requests, existing friends, pending duplicates, or >1 request to the same email in 24h
    # (including rejected requests — silently suppressed with identical 202 response for zero leakage).
    if recipient_id == sender_id:
        return sent_today

    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    latest = await db.scalar(
        select(FriendRequest).where(
            FriendRequest.sender_id == sender_id,
            func.lower(FriendRequest.recipient_email) == normalized_email,
        ).order_by(FriendRequest.created_at.desc()).limit(1).with_for_update()
    )
    if latest is not None and latest.created_at >= cutoff:
        return sent_today

    if recipient_id and await _friendship_exists(db, sender_id, recipient_id):
        return sent_today

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=settings.friend_request_expire_days)
    if latest is not None and latest.status == "pending":  # unanswered, maybe already expired
        latest.created_at, latest.expires_at, latest.recipient_id = now, expires_at, recipient_id
    else:
        db.add(
            FriendRequest(
                sender_id=sender_id,
                recipient_email=normalized_email,
                recipient_id=recipient_id,
                status="pending",
                expires_at=expires_at,
            )
        )
    await db.commit()

    if not recipient_id:
        # R5: write invitation to log (email not implemented in demo)
        logger.info(
            "FRIEND_INVITATION sender=%s recipient_email=%s", sender_id, normalized_email
        )
    return sent_today + 1


# ── list received requests ────────────────────────────────────────────────────

async def list_received_requests(
    db: AsyncSession, user_id: uuid.UUID, limit: int = 20, cursor: str | None = None
) -> tuple[list[dict], str | None]:
    now = datetime.now(timezone.utc)
    query = (
        select(FriendRequest)
        .where(
            FriendRequest.recipient_id == user_id,
            FriendRequest.status == "pending",
            FriendRequest.expires_at > now,
        )
        .order_by(FriendRequest.created_at.asc(), FriendRequest.request_id.asc())
        .limit(limit + 1)
    )
    if cursor is not None:
        cursor_ts, cursor_id = decode_cursor(cursor)
        query = query.where(
            tuple_(FriendRequest.created_at, FriendRequest.request_id)
            > (cursor_ts, cursor_id)
        )

    rows = (await db.scalars(query)).all()
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = (
        encode_cursor(page[-1].created_at, page[-1].request_id) if has_more else None
    )

    result = []
    for r in page:
        sender_profile = await db.get(Profile, r.sender_id)
        result.append({
            "request_id": r.request_id,
            "sender_id": r.sender_id,
            "sender_email": sender_profile.email if sender_profile else None,
            "sender_name": sender_profile.name if sender_profile else None,
            "recipient_email": r.recipient_email,
            "status": r.status,
            "created_at": r.created_at,
        })

    return result, next_cursor


# ── accept request ────────────────────────────────────────────────────────────

async def accept_request(
    db: AsyncSession, request_id: uuid.UUID, accepting_user_id: uuid.UUID
) -> Friendship:
    initial = (
        await db.execute(
            select(
                FriendRequest.sender_id,
                FriendRequest.recipient_id,
                FriendRequest.status,
            ).where(FriendRequest.request_id == request_id)
        )
    ).first()
    if (
        not initial
        or initial.recipient_id != accepting_user_id
        or initial.status != "pending"
        or initial.sender_id == accepting_user_id
    ):
        raise ValueError("not_found")

    # Lock both users' profile rows in deterministic UUID order (a < b) to serialize
    # concurrent accepts and prevent deadlocks while enforcing the R4 50-friend limit.
    a, b = _ordered(initial.sender_id, accepting_user_id)
    (
        await db.scalars(
            select(Profile)
            .where(Profile.user_id.in_([a, b]))
            .order_by(Profile.user_id.asc())
            .with_for_update()
        )
    ).all()

    req = await db.scalar(
        select(FriendRequest)
        .where(FriendRequest.request_id == request_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not req or req.recipient_id != accepting_user_id or req.status != "pending":
        raise ValueError("not_found")

    now = datetime.now(timezone.utc)
    if req.expires_at < now:
        req.status = "expired"
        await db.commit()
        raise ValueError("not_found")

    if await _friendship_exists(db, req.sender_id, accepting_user_id):
        req.status = "accepted"
        await db.commit()
        raise ValueError("not_found")

    # R4: both sides must be below the limit (serialized by profile row locks).
    if await _friend_count(db, accepting_user_id) >= settings.friend_limit:
        raise ValueError("friend_limit_reached")
    if await _friend_count(db, req.sender_id) >= settings.friend_limit:
        raise ValueError("friend_limit_reached")

    req.status = "accepted"

    friendship = Friendship(user_a_id=a, user_b_id=b, since=now)
    db.add(friendship)

    await _publish(db, "friendship.created", {
        "user_id": str(req.sender_id),
        "friend_id": str(accepting_user_id),
        "since": _iso(now),
    })

    await db.commit()
    await db.refresh(friendship)
    return friendship


# ── reject request ────────────────────────────────────────────────────────────

async def reject_request(
    db: AsyncSession, request_id: uuid.UUID, rejecting_user_id: uuid.UUID
) -> None:
    req = await db.scalar(
        select(FriendRequest)
        .where(FriendRequest.request_id == request_id)
        .with_for_update()
    )
    if (
        not req
        or req.recipient_id != rejecting_user_id
        or req.status != "pending"
    ):
        raise ValueError("not_found")

    req.status = "rejected"
    await db.commit()


# ── list friends ──────────────────────────────────────────────────────────────

async def list_friends(
    db: AsyncSession, user_id: uuid.UUID, limit: int = 20, cursor: str | None = None
) -> tuple[list[dict], str | None]:
    query = (
        select(Friendship)
        .where(
            or_(Friendship.user_a_id == user_id, Friendship.user_b_id == user_id)
        )
        .order_by(Friendship.since.asc(), Friendship.friendship_id.asc())
        .limit(limit + 1)
    )
    if cursor is not None:
        cursor_ts, cursor_id = decode_cursor(cursor)
        query = query.where(
            tuple_(Friendship.since, Friendship.friendship_id)
            > (cursor_ts, cursor_id)
        )

    rows = (await db.scalars(query)).all()
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = (
        encode_cursor(page[-1].since, page[-1].friendship_id) if has_more else None
    )

    result = []
    for f in page:
        friend_id = f.user_b_id if f.user_a_id == user_id else f.user_a_id
        friend_profile = await db.get(Profile, friend_id)
        result.append({
            "friendship_id": f.friendship_id,
            "friend_id": friend_id,
            "friend_email": friend_profile.email if friend_profile else "",
            "friend_name": friend_profile.name if friend_profile else None,
            "since": f.since,
        })

    return result, next_cursor


# ── remove friendship ─────────────────────────────────────────────────────────

async def remove_friendship(
    db: AsyncSession, user_id: uuid.UUID, friend_id: uuid.UUID
) -> None:
    a, b = _ordered(user_id, friend_id)
    friendship = await db.scalar(
        select(Friendship).where(
            Friendship.user_a_id == a, Friendship.user_b_id == b
        )
    )
    if not friendship:
        raise ValueError("not_found")

    await db.delete(friendship)

    await _publish(db, "friendship.removed", {
        "user_id": str(user_id),
        "friend_id": str(friend_id),
        "since": _iso(friendship.since),
    })

    await db.commit()
