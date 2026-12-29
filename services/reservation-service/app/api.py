"""Public API of holds, checkout, orders and tickets (SAD 3.2)."""
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, FastAPI, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ticketguard_common.auth import BuyerUser, CurrentUser, RegularUser
from ticketguard_common.errors import ProblemError, problem_response

from .beneficiaries import BeneficiaryService
from .checkout import CheckoutService
from .holds import HoldService, event_mismatch
from .sales import SalesService
from .seatmap import SeatMapService
from .tickets import TicketService

EventHeader = Annotated[uuid.UUID, Header(alias="X-Event-ID")]
KeyHeader = Annotated[uuid.UUID, Header(alias="Idempotency-Key")]
Limit = Annotated[int, Query(ge=1, le=100)]


class SeatAssignment(BaseModel):
    seat_id: str = Field(min_length=1, max_length=64, pattern=r"^[^\x00]+$")
    beneficiary_id: uuid.UUID


class HoldRequest(BaseModel):
    event_id: uuid.UUID
    # The limit of 6 is step 5 of the validation, not of the format; 100 only bounds the body.
    seats: list[SeatAssignment] = Field(max_length=100)


class PaymentMethod(BaseModel):
    type: Literal["simulated_card"]
    token: str = Field(min_length=1, max_length=255)


class CheckoutRequest(BaseModel):
    payment_method: PaymentMethod


def install_api(app: FastAPI, holds: HoldService, checkout: CheckoutService,
                tickets: TicketService, seat_map: SeatMapService,
                beneficiaries: BeneficiaryService, sales: SalesService) -> None:
    router = APIRouter(prefix="/v1/holds")

    @router.post("")
    async def create(body: HoldRequest, user: BuyerUser, event_id: EventHeader, key: KeyHeader,
                     # Optional here: the key is checked BEFORE the pass.
                     admission: Annotated[str | None, Header(alias="X-Admission-Pass")] = None):
        status, content, replayed = await holds.create(
            user.user_id, key, str(event_id), admission, body.model_dump(mode="json"))
        headers = {"Idempotent-Replayed": "true"} if replayed else None
        return JSONResponse(content, status, headers)

    @router.get("")
    async def list_holds(user: RegularUser, header: EventHeader, event_id: uuid.UUID,
                         status: Literal["active"] | None = None,
                         limit: Limit = 20, cursor: str | None = None):
        if header != event_id:
            raise event_mismatch()
        return await holds.list(user.user_id, str(event_id), status == "active", limit, cursor)

    @router.get("/{hold_id}")
    async def read(hold_id: uuid.UUID, user: RegularUser, event_id: EventHeader):
        return await holds.get(user.user_id, hold_id, str(event_id))

    @router.delete("/{hold_id}", status_code=204)
    async def cancel(hold_id: uuid.UUID, user: RegularUser, event_id: EventHeader):
        await holds.cancel(user.user_id, hold_id, str(event_id))

    @router.post("/{hold_id}/checkout")
    async def pay(hold_id: uuid.UUID, body: CheckoutRequest, user: RegularUser,
                  event_id: EventHeader, key: KeyHeader):
        answer = await checkout.checkout(user.user_id, key, hold_id, str(event_id),
                                         body.payment_method.model_dump())
        headers = {"Idempotent-Replayed": "true"} if answer.replayed else None
        if answer.status >= 400:
            return problem_response(answer.problem(), headers)
        return JSONResponse(answer.body, answer.status, headers)

    @app.get("/v1/orders/{order_id}")
    async def order(order_id: uuid.UUID, user: RegularUser, event_id: EventHeader):
        return await checkout.order(user.user_id, order_id, str(event_id))

    @app.get("/v1/tickets")
    async def list_tickets(user: RegularUser, role: Literal["holder", "buyer"],
                           limit: Limit = 20, cursor: str | None = None):
        return await tickets.list(user.user_id, role, limit, cursor)

    @app.get("/v1/tickets/{ticket_id}")
    async def ticket(ticket_id: uuid.UUID, user: RegularUser, event_id: EventHeader):
        return await tickets.get(user.user_id, ticket_id, str(event_id))

    @app.post("/v1/tickets/{ticket_id}/cancel")
    async def cancel_ticket(ticket_id: uuid.UUID, user: RegularUser, event_id: EventHeader):
        return await tickets.cancel(user.user_id, ticket_id, str(event_id))

    @app.get("/v1/seat-map/{event_id}")
    async def seats(event_id: uuid.UUID, user: RegularUser, header: EventHeader,
                    zone_id: Annotated[str | None, Query(min_length=1, max_length=64, pattern=r"^[^\x00]+$")] = None):
        if header != event_id:
            raise event_mismatch()
        return await seat_map.unavailable(event_id, zone_id)

    @app.get("/v1/beneficiaries/{event_id}")
    async def people(event_id: uuid.UUID, user: RegularUser, header: EventHeader):
        if header != event_id:
            raise event_mismatch()
        return await beneficiaries.list(user.user_id, event_id)

    @app.get("/v1/manager/events/{event_id}/sales")
    async def event_sales(event_id: uuid.UUID, user: CurrentUser, header: EventHeader):
        if user.role not in ("artist", "manager"):
            raise ProblemError(403, "forbidden", "Artist or manager role required",
                               "Only artists or managers can read the sales of their events.")
        return await sales.totals(user.user_id, event_id, header)

    app.include_router(router)
