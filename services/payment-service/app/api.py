"""API interna (SAD 3.2): sin ruta pública y con token de servicio."""
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ticketguard_common.auth import require_service_scope
from ticketguard_common.errors import ProblemError

from .payments import PaymentService


class Money(BaseModel):
    amount_minor: int = Field(ge=0, le=2**62)
    currency: Literal["MXN"]


class PaymentMethod(BaseModel):
    type: Literal["simulated_card"]
    token: str = Field(min_length=1, max_length=255)


class PaymentRequest(BaseModel):
    order_id: uuid.UUID
    amount: Money
    payment_method: PaymentMethod


def install_api(app: FastAPI, payments: PaymentService, secret: str) -> None:
    router = APIRouter(prefix="/internal/v1/payments", dependencies=[
        Depends(require_service_scope(secret, "payment-service", "payments:write"))])

    @router.post("")
    async def create(body: PaymentRequest,
                     key: Annotated[uuid.UUID, Header(alias="Idempotency-Key")]):
        if key != body.order_id:
            raise ProblemError(422, "validation_error", "Invalid request",
                               "Idempotency-Key must be the order_id.")
        payment, replayed = await payments.create(
            body.order_id, body.amount.amount_minor, body.payment_method.model_dump())
        return JSONResponse(payment, 200 if replayed else 201,
                            {"Idempotent-Replayed": "true"} if replayed else None)

    @router.get("")
    async def find(idempotency_key: uuid.UUID):
        return await payments.find(order_id=idempotency_key)

    @router.get("/{payment_id}")
    async def read(payment_id: uuid.UUID):
        return await payments.find(payment_id=payment_id)

    @router.post("/{payment_id}/refunds")
    async def refund(payment_id: uuid.UUID):
        return await payments.refund(payment_id)

    app.include_router(router)
