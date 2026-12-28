"""Reglas puras de la retención (R4, R6, R7)."""
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import NamedTuple

from ticketguard_common.errors import ProblemError

FRIENDSHIP_MIN_AGE = timedelta(hours=24)


class Seat(NamedTuple):
    seat_id: str
    zone_id: str
    row_id: str
    number: int
    price_minor: int


def check_seats(requested: Sequence[str], found: Sequence[Seat], limit: int) -> None:
    """R7: de 1 a `limit` asientos distintos y contiguos de una fila."""

    def fail(detail: str) -> None:
        raise ProblemError(422, "seats_not_contiguous", "Seats not contiguous", detail)

    if not 1 <= len(requested) <= limit:
        fail(f"Choose 1 to {limit} seats.")
    if len(set(requested)) != len(requested):
        fail("A seat is repeated.")
    if len(found) != len(requested):
        fail("A seat does not exist in this event.")
    if len({(s.zone_id, s.row_id) for s in found}) != 1:
        fail("All seats must be in the same zone and row.")
    numbers = sorted(s.number for s in found)
    if numbers != list(range(numbers[0], numbers[0] + len(numbers))):
        fail("Seats must be consecutive.")


def check_beneficiaries(buyer: str, beneficiaries: Sequence[str],
                        friends: Mapping[str, datetime], sale_opens_at: datetime) -> None:
    """R6 y R4: el comprador o amigos con 24 h de antigüedad a la apertura."""

    def fail(reason: str, detail: str) -> None:
        raise ProblemError(422, "invalid_beneficiary", "Invalid beneficiary", detail, reason=reason)

    if len(set(beneficiaries)) != len(beneficiaries):
        fail("duplicate_beneficiary", "Each seat needs a different beneficiary.")
    for user in beneficiaries:
        if user == buyer:
            continue
        if user not in friends:
            fail("not_friend", f"{user} is not a friend of the buyer.")
        if friends[user] > sale_opens_at - FRIENDSHIP_MIN_AGE:
            fail("friendship_too_recent", f"The friendship with {user} is too recent.")
