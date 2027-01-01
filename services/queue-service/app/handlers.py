"""Consumers. Each Lua script records the message and applies its effect in the same run."""
import logging
import uuid
from datetime import datetime

from ticketguard_common.messaging.consumer import PermanentError
from ticketguard_common.messaging.envelope import Envelope

from . import metrics
from .store import QueueStore

log = logging.getLogger("ticketguard.holds")

STATUSES = {"ON_SALE", "PAUSED", "CANCELLED", "CLOSED"}


def _us(value: datetime) -> int:
    return round(value.timestamp() * 1_000_000)


def _date_ms(value: str) -> int:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("date without a time zone")
    return _us(parsed) // 1000


def _id(value: str) -> str:
    return str(uuid.UUID(value))


def make_handlers(store: QueueStore) -> dict:
    def permanent(prepare):
        """A body outside the contract does not improve with retries: it goes to the DLQ."""

        async def handler(_redis, envelope: Envelope, key: str) -> str:
            try:
                call = prepare(envelope, envelope.data, key)
            except (KeyError, ValueError, TypeError, AttributeError) as exc:
                raise PermanentError("invalid data") from exc
            return await call

        return handler

    def published(envelope, d, key):
        capacity = sum(len(row["seats"]) for zone in d["zones"] for row in zone["rows"])
        if capacity < 1:
            raise ValueError("no seats")
        sale_ms = _date_ms(d["sale_opens_at"])
        opens_before_ms = None
        if d.get("queue_opens_at") is not None:
            opens_before_ms = sale_ms - _date_ms(d["queue_opens_at"])
            if opens_before_ms < 0:
                raise ValueError("the queue would open after the sale")
        return store.published(key, _id(d["event_id"]), capacity, sale_ms, _us(envelope.occurred_at),
                               opens_before_ms)

    def status_changed(envelope, d, key):
        if d["status"] not in STATUSES:
            raise ValueError("unknown status")
        return store.status_changed(key, _id(d["event_id"]), d["status"],
                                    _date_ms(d["sale_opens_at"]), _us(envelope.occurred_at))

    def hold_created(_envelope, d, key):
        event, user, pass_id = _id(d["event_id"]), _id(d["user_id"]), str(d["pass_id"])

        async def apply() -> str:
            result = await store.hold(key, event, user, pass_id, "created")
            if result == "LATE":
                metrics.LATE_HOLD_CREATED.labels(event).inc()
                log.warning("late hold.created: the hold does not count for the cap")
            return result

        return apply()

    def hold_closed(_envelope, d, key):
        return store.hold(key, _id(d["event_id"]), _id(d["user_id"]), str(d["pass_id"]), "closed",
                          str(d["reason"]), int(d["attempts"]))

    def friendship(active: bool):
        def prepare(envelope, d, key):
            low, high = sorted((_id(d["user_id"]), _id(d["friend_id"])))
            if low == high:
                raise ValueError("friendship with oneself")
            return store.friendship(key, low, high, _date_ms(d["since"]), active, _us(envelope.occurred_at))

        return prepare

    def ticket_issued(_envelope, d, key):
        return store.ticket(key, _id(d["event_id"]), _id(d["holder_id"]), _id(d["payer_id"]),
                            _id(d["ticket_id"]), str(d["seat_id"]))

    def ticket_cancelled(_envelope, d, key):
        return store.ticket_cancelled(key, _id(d["event_id"]), _id(d["holder_id"]), _id(d["payer_id"]),
                                      _id(d["ticket_id"]))

    def sold_out(envelope, d, key):
        if not isinstance(d["sold_out"], bool):
            raise ValueError("sold_out must be a boolean")
        return store.sold_out(key, _id(d["event_id"]), d["sold_out"], _us(envelope.occurred_at))

    return {"event.published": permanent(published),
            "event.status_changed": permanent(status_changed),
            "hold.created": permanent(hold_created), "hold.closed": permanent(hold_closed),
            # IMP-48: only for the notices of the queue.
            "friendship.created": permanent(friendship(True)),
            "friendship.removed": permanent(friendship(False)),
            "ticket.issued": permanent(ticket_issued),
            "ticket.cancelled": permanent(ticket_cancelled),
            "event.sold_out": permanent(sold_out)}
