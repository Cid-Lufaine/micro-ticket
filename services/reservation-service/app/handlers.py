"""Consumers: they run in the transaction that records the message in processed_messages."""
import json
import uuid
from datetime import datetime

from sqlalchemy import text

from ticketguard_common.messaging.consumer import PermanentError

from . import closing
from .payments import Payment
from .settlement import settle

STATUSES = {"ON_SALE", "PAUSED", "CANCELLED", "CLOSED"}


def _id(value: str) -> str:
    return str(uuid.UUID(value))


def _date(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("date without a time zone")
    return parsed


def _permanent(prepare):
    """A body outside the contract does not improve with retries: it goes to the DLQ."""

    async def handler(session, envelope) -> None:
        try:
            steps = prepare(envelope, envelope.data)
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise PermanentError("invalid data") from exc
        for sql, args in steps:
            await session.execute(text(sql), args)

    return handler


# sale_opens_at: the most recent message wins, from published or from status_changed (ON_SALE).
_OPENS = ("sale_opens_at = CASE WHEN {when} excluded.opens_src >= events.opens_src "
          "THEN excluded.sale_opens_at ELSE events.sale_opens_at END, "
          "opens_src = CASE WHEN {when} excluded.opens_src >= events.opens_src "
          "THEN excluded.opens_src ELSE events.opens_src END")


def published(envelope, d):
    event = _id(d["event_id"])
    zones = [z["zone_id"] for z in d["zones"]]
    seats = [{"seat_id": s["seat_id"], "zone_id": z["zone_id"], "row_id": r["row_id"],
              "number": int(s["number"]), "price_minor": int(z["price"]["amount_minor"])}
             for z in d["zones"] for r in z["rows"] for s in r["seats"]]
    if not seats:
        raise ValueError("no seats")
    return [
        ("INSERT INTO events (event_id, owner_id, sale_opens_at, starts_at, published_at, opens_src, "
         "cancellation_window_hours) VALUES (:e, :owner, :opens, :starts, :at, :at, :window) "
         "ON CONFLICT (event_id) DO UPDATE SET "
         "owner_id = excluded.owner_id, starts_at = excluded.starts_at, "
         "cancellation_window_hours = excluded.cancellation_window_hours, "
         "published_at = greatest(events.published_at, excluded.published_at), "
         + _OPENS.format(when=""),
         {"e": event, "owner": _id(d["owner_id"]), "opens": _date(d["sale_opens_at"]),
          "starts": _date(d["starts_at"]), "at": envelope.occurred_at,
          "window": int(d.get("cancellation_window_hours", 48))}),
        ("INSERT INTO zones (event_id, zone_id) SELECT CAST(:e AS uuid), z "
         "FROM unnest(CAST(:zones AS text[])) z ON CONFLICT DO NOTHING",
         {"e": event, "zones": zones}),
        # Existing seats are not touched: repeating the message frees and duplicates nothing.
        ("INSERT INTO seats (event_id, seat_id, zone_id, row_id, number, price_minor) "
         "SELECT CAST(:e AS uuid), seat_id, zone_id, row_id, number, price_minor "
         "FROM json_to_recordset(CAST(:seats AS json)) AS s(seat_id text, zone_id text, "
         "row_id text, number int, price_minor bigint) ON CONFLICT DO NOTHING",
         {"e": event, "seats": json.dumps(seats)}),
        ("INSERT INTO availability_changes (event_id, zone_id) SELECT CAST(:e AS uuid), z "
         "FROM unnest(CAST(:zones AS text[])) z", {"e": event, "zones": zones})]


def status_changed(envelope, d):
    if d["status"] not in STATUSES:
        raise ValueError("unknown status")
    # CANCELLED and CLOSED are final. The sweeper closes the holds of a cancelled event.
    return [(
        "INSERT INTO events (event_id, sale_status, sale_opens_at, status_at, opens_src) "
        "VALUES (:e, :status, :opens, :at, :at) ON CONFLICT (event_id) DO UPDATE SET "
        "sale_status = excluded.sale_status, status_at = excluded.status_at, "
        + _OPENS.format(when="excluded.sale_status = 'ON_SALE' AND ")
        + " WHERE events.sale_status NOT IN ('CANCELLED','CLOSED') "
        "AND (events.status_at IS NULL OR excluded.status_at >= events.status_at)",
        {"e": _id(d["event_id"]), "status": d["status"], "opens": _date(d["sale_opens_at"]),
         "at": envelope.occurred_at})]


async def prices_changed(session, envelope) -> None:
    """R14: the new prices apply to holds created from now on; an older message never overwrites a newer one."""
    d = envelope.data
    try:
        event = _id(d["event_id"])
        prices = {str(z["zone_id"]): int(z["price"]["amount_minor"]) for z in d["zones"]}
        if not prices or min(prices.values()) < 0:
            raise ValueError("invalid prices")
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise PermanentError("invalid event.prices_changed data") from exc
    known = (await session.execute(text(
        "SELECT 1 FROM events WHERE event_id = :e AND published_at IS NOT NULL"), {"e": event})).first()
    if known is None:  # ahead of its event.published: the consumer's retries wait for it
        raise RuntimeError("prices of an event that has not arrived yet")
    zones = (await session.execute(text(
        "UPDATE zones SET priced_at = :at WHERE event_id = :e AND zone_id = ANY(:zones) "
        "AND (priced_at IS NULL OR priced_at <= :at) RETURNING zone_id"),
        {"e": event, "zones": list(prices), "at": envelope.occurred_at})).scalars().all()
    # Seats are locked in the same order as a hold does, so that they cannot deadlock.
    await session.execute(text(
        "UPDATE seats s SET price_minor = f.price FROM (SELECT seat_id, p.price FROM seats "
        "JOIN unnest(CAST(:zones AS text[]), CAST(:prices AS bigint[])) AS p(zone_id, price) USING (zone_id) "
        "WHERE event_id = :e AND price_minor <> p.price ORDER BY seat_id FOR NO KEY UPDATE OF seats) f "
        "WHERE s.event_id = :e AND s.seat_id = f.seat_id"),
        {"e": event, "zones": zones, "prices": [prices[z] for z in zones]})


def _friendship(active: bool):
    def prepare(envelope, d):
        a, b = sorted((uuid.UUID(d["user_id"]), uuid.UUID(d["friend_id"])))
        if a == b:
            raise ValueError("friendship with oneself")
        return [(
            "INSERT INTO friend_links (user_id, friend_id, since, active, changed_at) "
            "VALUES (:a, :b, :since, :active, :at) ON CONFLICT (user_id, friend_id) DO UPDATE SET "
            "since = excluded.since, active = excluded.active, changed_at = excluded.changed_at "
            "WHERE excluded.changed_at >= friend_links.changed_at",
            {"a": a, "b": b, "since": _date(d["since"]), "active": active,
             "at": envelope.occurred_at})]

    return prepare


def identity_changed(envelope, d):
    if not isinstance(d["identity_verified"], bool):
        raise ValueError("identity_verified is not a boolean")
    return [("INSERT INTO identity_checks (user_id, verified, changed_at) VALUES (:u, :v, :at) "
             "ON CONFLICT (user_id) DO UPDATE SET verified = excluded.verified, changed_at = excluded.changed_at "
             "WHERE excluded.changed_at >= identity_checks.changed_at",
             {"u": _id(d["user_id"]), "v": d["identity_verified"], "at": envelope.occurred_at})]


def _pass(d) -> dict:
    if not isinstance(d["pass_id"], str) or not 22 <= len(d["pass_id"]) <= 64:
        raise ValueError("invalid pass")
    return {"p": d["pass_id"], "e": _id(d["event_id"]), "u": _id(d["user_id"])}


def granted(_envelope, d):
    # DO NOTHING: if admission.ended came first, the pass stays ended.
    return [("INSERT INTO admissions (pass_id, event_id, user_id, status, inactive_expires_at) "
             "VALUES (:p, :e, :u, 'GRANTED', :until) ON CONFLICT (pass_id) DO NOTHING",
             _pass(d) | {"until": _date(d["inactive_expires_at"])})]


def ended(_envelope, d):
    return [("INSERT INTO admissions (pass_id, event_id, user_id, status, ended_reason) "
             "VALUES (:p, :e, :u, 'ENDED', :reason) ON CONFLICT (pass_id) DO UPDATE SET "
             "status = 'ENDED', ended_reason = excluded.ended_reason",
             _pass(d) | {"reason": str(d["reason"])})]


def payment_completed(max_attempts: int):
    """The same path as the synchronous answer; the second notice has no effect (I4)."""

    async def handler(session, envelope) -> None:
        d = envelope.data
        try:
            order_id = uuid.UUID(d["order_id"])
            payment = Payment(uuid.UUID(d["payment_id"]), d["status"], d["failure_code"])
            if not payment.decided:
                raise ValueError("unknown status")
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise PermanentError("invalid data") from exc
        closing.count(await settle(session, order_id, payment, max_attempts=max_attempts))

    return handler


HANDLERS = {
    "event.published": _permanent(published), "event.status_changed": _permanent(status_changed),
    "event.prices_changed": prices_changed,
    "friendship.created": _permanent(_friendship(True)),
    "friendship.removed": _permanent(_friendship(False)),
    "admission.granted": _permanent(granted), "admission.ended": _permanent(ended),
    "user.identity_changed": _permanent(identity_changed)}


def make_handlers(max_attempts: int) -> dict:
    return HANDLERS | {"payment.completed": payment_completed(max_attempts)}
