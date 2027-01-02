"""Who a user can buy seats for in an event (IMP-49).

For the list of the seat map: the user and their friends, marking who already has a seat (I2, held or
sold), which friendships do not count yet (R4) and which friends have not done the simulated check of their
profile (IMP-59). It only informs: the hold checks everything again, except that simulated check.
"""
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.errors import not_found

from .rules import FRIENDSHIP_MIN_AGE


class BeneficiaryService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self.sessions = sessions

    async def list(self, user: str, event_id: uuid.UUID) -> dict:
        me = uuid.UUID(user)
        async with self.sessions() as session:
            opens = (await session.execute(text("SELECT sale_opens_at FROM events WHERE event_id = :e"),
                                           {"e": event_id})).scalar()
            if opens is None:
                raise not_found()
            friends = (await session.execute(text(
                "SELECT friend_id, since FROM friend_links WHERE active AND user_id = :u "
                "UNION ALL SELECT user_id, since FROM friend_links WHERE active AND friend_id = :u "
                "ORDER BY 1"), {"u": me})).all()
            people = [me, *(f for f, _ in friends)]
            seated = set((await session.execute(text(
                "SELECT user_id FROM claims WHERE event_id = :e AND user_id = ANY(:people)"),
                {"e": event_id, "people": people})).scalars())
            checked = set((await session.execute(text(
                "SELECT user_id FROM identity_checks WHERE verified AND user_id = ANY(:people)"),
                {"people": people})).scalars())
            # I3: one active purchase per account and event; unlocked again if all tickets are cancelled.
            bought = (await session.execute(text(
                "SELECT EXISTS (SELECT 1 FROM reservations WHERE event_id = :e AND buyer_id = :u "
                "AND status = 'CONFIRMED' AND active_buyer)"), {"e": event_id, "u": me})).scalar()

        def person(user_id: uuid.UUID, since=None) -> dict:
            reason = None
            if user_id in seated:
                reason = "has_seat"
            elif since is not None and since > opens - FRIENDSHIP_MIN_AGE:
                reason = "friendship_too_recent"
            elif since is not None and user_id not in checked:
                reason = "not_verified"
            body = {"user_id": str(user_id), "is_self": user_id == me, "available": reason is None}
            return body | ({"reason": reason} if reason else {})

        return {"event_id": str(event_id), "can_buy": not bought,
                "people": [person(me), *(person(f, since) for f, since in friends)]}
