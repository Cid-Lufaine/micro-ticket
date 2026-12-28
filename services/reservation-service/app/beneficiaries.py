"""A quién puede comprarle asientos un usuario en un evento (IMP-49).

Para la lista del mapa: el propio usuario y sus amigos, marcando quién ya tiene asiento (I2, retenido o
vendido) y qué amistades aún no cuentan (R4). Es informativa: la retención vuelve a comprobarlo todo.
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
            # I3: una compra por cuenta y evento; tras confirmarla ya no puede retener.
            bought = (await session.execute(text(
                "SELECT EXISTS (SELECT 1 FROM reservations WHERE event_id = :e AND buyer_id = :u "
                "AND status = 'CONFIRMED')"), {"e": event_id, "u": me})).scalar()

        def person(user_id: uuid.UUID, since=None) -> dict:
            reason = None
            if user_id in seated:
                reason = "has_seat"
            elif since is not None and since > opens - FRIENDSHIP_MIN_AGE:
                reason = "friendship_too_recent"
            body = {"user_id": str(user_id), "is_self": user_id == me, "available": reason is None}
            return body | ({"reason": reason} if reason else {})

        return {"event_id": str(event_id), "can_buy": not bought,
                "people": [person(me), *(person(f, since) for f, since in friends)]}
