"""Seat holds (UC09, UC10, UC15): transaction that creates them, query and cancellation."""
import base64
import json
import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.errors import ProblemError, not_found, service_unavailable
from ticketguard_common.messaging.envelope import Envelope

from . import closing, idempotency, metrics
from .rules import Seat, check_beneficiaries, check_seats
from .settings import Settings

PASS = re.compile(r"[A-Za-z0-9_-]{22,64}")


def iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def event_mismatch() -> ProblemError:
    return ProblemError(422, "event_mismatch", "Event mismatch",
                        "X-Event-ID does not match the requested event.")


def _invalid_pass() -> ProblemError:
    return ProblemError(403, "invalid_admission_pass", "Invalid admission pass")


class HoldService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings):
        self.sessions, self.s = sessions, settings

    # --- Create -----------------------------------------------------------------

    async def create(self, buyer: str, key: uuid.UUID, header_event: str, pass_id: str | None,
                     body: dict) -> tuple[int, dict, bool]:
        """(HTTP status, body, repeated). Any exception undoes everything (R9): it does not count as an attempt.

        The order of the steps is part of the contract (plan, Phase 2).
        """
        event = body["event_id"]
        seat_ids = [s["seat_id"] for s in body["seats"]]
        beneficiaries = [s["beneficiary_id"] for s in body["seats"]]
        async with self.sessions.begin() as session:
            # 1. Idempotency
            replay = await idempotency.claim(
                session, buyer, key, idempotency.request_hash("POST /v1/holds", body))
            if replay is not None:
                return (*replay, True)
            # 2. Event
            if header_event != event:
                raise event_mismatch()
            # 3. Pass
            attempts = await self._check_pass(session, buyer, event, pass_id)
            # 4. Sale
            # The sale and its seats in one round trip; without a matching seat the row brings seat_id NULL.
            rows = (await session.execute(text(
                "SELECT e.sale_status, e.sale_opens_at, e.published_at, "
                "e.starts_at <= clock_timestamp() AS started, "
                "s.seat_id, s.zone_id, s.row_id, s.number, s.price_minor FROM events e "
                "LEFT JOIN seats s ON s.event_id = e.event_id AND s.seat_id = ANY(:ids) "
                "WHERE e.event_id = :e"), {"e": event, "ids": seat_ids})).all()
            sale = rows[0] if rows else None
            if sale is None or sale.published_at is None or sale.sale_status != "ON_SALE":
                raise ProblemError(409, "sale_not_open", "Sale not open")
            if sale.started:  # R16: checked here too, without waiting for catalog's CLOSED
                raise ProblemError(409, "sale_not_open", "Sale not open", "The event has already started.")
            # 5. Adjacent seats
            found = [Seat(*r[4:]) for r in rows if r.seat_id is not None]
            check_seats(seat_ids, found, self.s.max_seats_per_hold)
            # 6. Beneficiaries
            friends = await self._friends(session, buyer, beneficiaries)
            check_beneficiaries(buyer, beneficiaries, friends, sale.sale_opens_at)
            # 7. Hold
            status, response = await self._hold(
                session, buyer, event, pass_id, body["seats"], found, attempts)
            await idempotency.store(session, buyer, key, status, response)
        if status == 201:
            metrics.HOLDS.labels(event).inc()
        return status, response, False

    async def _check_pass(self, session, buyer, event, pass_id) -> int:
        """Locks the pass until the end of the transaction and returns its failed attempts."""
        if pass_id is None:
            raise ProblemError(400, "missing_header", "Missing header",
                               "Header X-Admission-Pass is required.")
        if not PASS.fullmatch(pass_id):
            raise _invalid_pass()
        args = {"p": pass_id, "e": event, "u": buyer}
        admission = (await session.execute(text(
            "SELECT status, inactive_expires_at FROM admissions "
            "WHERE pass_id = :p AND event_id = :e AND user_id = :u FOR NO KEY UPDATE"),
            args)).first()
        if admission is None:
            foreign = (await session.execute(text(
                "SELECT 1 FROM admissions WHERE pass_id = :p "
                "AND (event_id, user_id) <> (CAST(:e AS uuid), CAST(:u AS uuid))"), args)).first()
            if foreign:
                raise _invalid_pass()
            raise ProblemError(403, "admission_not_ready", "Admission not ready",
                               "The admission has not arrived yet; retry.", retry_after=1)
        # Separate query: after waiting for the lock a new view of the attempts is needed.
        now = (await session.execute(text(
            "SELECT clock_timestamp() AS at, "
            "coalesce((SELECT count FROM attempts WHERE event_id = :e AND user_id = :u "
            "          AND pass_id = :p), 0) AS attempts, "
            "EXISTS (SELECT 1 FROM reservations WHERE pass_id = :p) AS used"), args)).one()
        if now.attempts >= self.s.max_failed_attempts:  # wins over an ended pass (IMP-6)
            raise ProblemError(403, "attempts_exhausted", "Attempts exhausted",
                               "The pass has no attempts left; join the queue again.",
                               attempts_left=0)
        if admission.status != "GRANTED":
            raise _invalid_pass()
        if not now.used and now.at >= admission.inactive_expires_at:  # D4b
            raise ProblemError(403, "admission_expired", "Admission expired",
                               "The first hold was not made in time.")
        return now.attempts

    @staticmethod
    async def _friends(session, buyer, beneficiaries) -> dict[str, datetime]:
        others = [b for b in beneficiaries if b != buyer]
        if not others:
            return {}
        rows = await session.execute(text(
            "SELECT friend_id, since FROM friend_links "
            "WHERE active AND user_id = :u AND friend_id = ANY(CAST(:o AS uuid[])) "
            "UNION ALL SELECT user_id, since FROM friend_links "
            "WHERE active AND friend_id = :u AND user_id = ANY(CAST(:o AS uuid[]))"),
            {"u": buyer, "o": others})
        return {str(user): since for user, since in rows}

    async def _hold(self, session, buyer, event, pass_id, seats, found, attempts) -> tuple[int, dict]:
        hold_id = uuid.uuid4()
        prices = {s.seat_id: s.price_minor for s in found}  # kept with the hold: what is charged and refunded
        total = sum(prices.values())
        # I3 and I2 in one statement. The claims go in a fixed order, so that two holds with beneficiaries in
        # common do not deadlock; without a reservation (I3) there is nothing to claim.
        row = (await session.execute(text(
            "WITH r AS (INSERT INTO reservations (id, event_id, buyer_id, pass_id, status, total_minor, "
            "created_at, expires_at) VALUES (:id, :e, :u, :p, 'ACTIVE', :total, "
            "clock_timestamp(), least(clock_timestamp() + :duration, "  # R16: no hold outlives the start
            "(SELECT starts_at FROM events WHERE event_id = :e))) "
            "ON CONFLICT (event_id, buyer_id) WHERE status IN ('ACTIVE','PAYING','CONFIRMED') AND active_buyer "
            "DO NOTHING RETURNING id, event_id, created_at, expires_at), "
            "c AS (INSERT INTO claims (event_id, user_id, reservation_id) "
            "SELECT r.event_id, u, r.id FROM r, unnest(CAST(:users AS uuid[])) AS u ORDER BY u "
            "ON CONFLICT DO NOTHING RETURNING 1) "
            "SELECT created_at, expires_at, (SELECT count(*) FROM c) AS claimed FROM r"),
            {"id": hold_id, "e": event, "u": buyer, "p": pass_id, "total": total,
             "duration": timedelta(seconds=self.s.hold_duration_sec),
             "users": [s["beneficiary_id"] for s in seats]})).first()
        if row is None:
            return await self._existing(session, buyer, event)
        if row.claimed != len(seats):
            raise ProblemError(409, "beneficiary_already_has_ticket",
                               "Beneficiary already has a seat",
                               "A beneficiary already has a seat in this event.")
        # I1: a single UPDATE, all or nothing; locks in order and only the free ones.
        wanted = [s["seat_id"] for s in seats]
        held = (await session.execute(text(
            "UPDATE seats s SET status = 'HELD' FROM (SELECT event_id, seat_id FROM seats "
            "WHERE event_id = :e AND seat_id = ANY(:ids) AND status = 'FREE' "
            "ORDER BY seat_id FOR NO KEY UPDATE) f "
            "WHERE s.event_id = f.event_id AND s.seat_id = f.seat_id AND s.status = 'FREE' "
            "RETURNING s.seat_id"), {"e": event, "ids": wanted})).scalars().all()
        if len(held) != len(wanted):
            lost = next(s for s in wanted if s not in held)
            raise ProblemError(409, "seats_unavailable", "Seats not available",
                               f"Seat {lost} is no longer free.")
        message = Envelope(type="hold.created", producer=closing.PRODUCER, data={
            "hold_id": str(hold_id), "event_id": event, "user_id": buyer, "pass_id": pass_id,
            "created_at": iso(row.created_at), "expires_at": iso(row.expires_at)})
        # The seats, the availability note and the outbox message (as add_to_outbox does) in one round trip.
        await session.execute(text(
            "WITH rs AS (INSERT INTO reservation_seats "
            "(reservation_id, event_id, seat_id, beneficiary_id, price_minor) "
            "SELECT CAST(:id AS uuid), CAST(:e AS uuid), x.* FROM unnest(CAST(:seats AS text[]), "
            "CAST(:users AS uuid[]), CAST(:prices AS bigint[])) AS x), "
            "a AS (INSERT INTO availability_changes (event_id, zone_id) VALUES (:e, :z)) "
            "INSERT INTO outbox (event_id, type, envelope) VALUES (:mid, :type, CAST(:envelope AS jsonb))"),
            {"id": hold_id, "e": event, "z": found[0].zone_id, "seats": wanted,
             "users": [s["beneficiary_id"] for s in seats], "prices": [prices[s] for s in wanted],
             "mid": message.event_id, "type": message.type,
             "envelope": json.dumps(message.model_dump(mode="json"))})
        order = {s.seat_id: s.number for s in found}
        seats = sorted(seats, key=lambda s: order[s["seat_id"]])
        return 201, self._present(hold_id, "ACTIVE", event, row.expires_at, attempts, seats, total)

    async def _existing(self, session, buyer, event) -> tuple[int, dict]:
        found = await self._fetch(
            session, "r.event_id = :e AND r.buyer_id = :u "
            "AND r.status IN ('ACTIVE','PAYING','CONFIRMED') AND r.active_buyer", {"e": event, "u": buyer})
        if not found:  # it ended between the two queries (with another pass)
            raise service_unavailable()
        if found[0]["status"] == "CONFIRMED":
            raise ProblemError(409, "already_has_ticket", "Already has a ticket")
        return 200, found[0]

    # --- Query and cancel ------------------------------------------------------

    def _present(self, hold_id, status, event, expires_at, attempts, seats, total,
                 order_id=None) -> dict:
        hold = {"id": str(hold_id), "status": status, "event_id": str(event),
                "expires_at": iso(expires_at),
                "attempts_left": max(0, self.s.max_failed_attempts - attempts),
                "seats": [{"seat_id": s["seat_id"], "beneficiary_id": s["beneficiary_id"]}
                          for s in seats],
                "total": {"amount_minor": total, "currency": "MXN"}}
        return hold | {"order_id": str(order_id)} if order_id else hold

    async def _fetch(self, session, where: str, args: dict, limit: int = 1) -> list[dict]:
        """`where` is always a constant of this module."""
        rows = (await session.execute(text(
            "SELECT r.id, r.status, r.event_id, r.expires_at, r.total_minor, "
            "coalesce(a.count, 0) AS attempts, o.id AS order_id, "
            "(SELECT json_agg(json_build_object('seat_id', rs.seat_id, "
            "  'beneficiary_id', rs.beneficiary_id) ORDER BY s.number) "
            " FROM reservation_seats rs JOIN seats s USING (event_id, seat_id) "
            " WHERE rs.reservation_id = r.id) AS seats "
            "FROM reservations r LEFT JOIN orders o ON o.reservation_id = r.id "
            "LEFT JOIN attempts a "
            "ON (a.event_id, a.user_id, a.pass_id) = (r.event_id, r.buyer_id, r.pass_id) "
            f"WHERE {where} ORDER BY r.created_at DESC, r.id DESC LIMIT :limit"),
            args | {"limit": limit})).all()
        return [self._present(r.id, r.status, r.event_id, r.expires_at, r.attempts, r.seats,
                              r.total_minor, r.order_id) for r in rows]

    async def get(self, buyer: str, hold_id: uuid.UUID, header_event: str) -> dict:
        async with self.sessions() as session:
            found = await self._fetch(session, "r.id = :id AND r.buyer_id = :u",
                                      {"id": hold_id, "u": buyer})
        if not found:
            raise not_found()
        if found[0]["event_id"] != header_event:
            raise event_mismatch()
        return found[0]

    async def list(self, buyer: str, event: str, active: bool, limit: int,
                   cursor: str | None) -> dict:
        where, args = "r.event_id = :e AND r.buyer_id = :u", {"e": event, "u": buyer}
        if active:
            where += " AND r.status IN ('ACTIVE','PAYING')"
        if cursor is not None:
            try:
                args["c"] = uuid.UUID(bytes=base64.urlsafe_b64decode(cursor))
            except ValueError as exc:
                raise ProblemError(422, "validation_error", "Invalid request",
                                   "Invalid cursor.") from exc
            where += (" AND (r.created_at, r.id) < (SELECT created_at, id FROM reservations "
                      "WHERE id = :c AND buyer_id = :u)")
        async with self.sessions() as session:
            items = await self._fetch(session, where, args, limit + 1)
        more = len(items) > limit
        items = items[:limit]
        last = base64.urlsafe_b64encode(uuid.UUID(items[-1]["id"]).bytes).decode() if more else None
        return {"items": items, "next_cursor": last}

    async def cancel(self, buyer: str, hold_id: uuid.UUID, header_event: str) -> None:
        async with self.sessions.begin() as session:
            hold = (await session.execute(text(
                "SELECT event_id, pass_id FROM reservations WHERE id = :id AND buyer_id = :u"),
                {"id": hold_id, "u": buyer})).first()
            if hold is None:
                raise not_found()
            if str(hold.event_id) != header_event:
                raise event_mismatch()
            # The pass before the reservation: same order as the hold.
            await session.execute(text(
                "SELECT 1 FROM admissions WHERE pass_id = :p FOR NO KEY UPDATE"),
                {"p": hold.pass_id})
            messages = await closing.release(session, [hold_id], "CANCELLED", "CANCELLED_BY_USER",
                                             max_attempts=self.s.max_failed_attempts)
            if not messages:
                raise ProblemError(409, "invalid_transition", "Invalid transition",
                                   "The hold is no longer active.")
        closing.count(messages)
