"""psp-sim: simulated payment provider with injectable failures (SAD 3.2, R11). State only in memory."""
import asyncio
import random
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import Literal

from fastapi import Response
from pydantic import BaseModel, Field, model_validator

from ticketguard_common.app import create_app
from ticketguard_common.errors import ProblemError, not_found, service_unavailable
from ticketguard_common.settings import CommonSettings

KEEP = 100_000  # charges remembered


class Settings(CommonSettings):
    service_name: str = "psp-sim"
    psp_approval_rate: float = Field(default=0.8, ge=0, le=1)
    psp_delay_min_ms: int = Field(default=100, ge=0)
    psp_delay_max_ms: int = Field(default=500, ge=0)
    psp_slow_delay_min_ms: int = Field(default=3000, ge=0)
    psp_slow_delay_max_ms: int = Field(default=6000, ge=0)


class Faults(BaseModel):
    delay_min_ms: int | None = Field(default=None, ge=0)
    delay_max_ms: int | None = Field(default=None, ge=0)
    approval_rate: float | None = Field(default=None, ge=0, le=1)
    mode: Literal["normal", "slow", "down"] | None = None

    @model_validator(mode="after")
    def _range(self):
        low, high = self.delay_min_ms, self.delay_max_ms
        if (low is None) != (high is None) or (low is not None and low > high):
            raise ValueError("delay_min_ms and delay_max_ms go together, in order")
        return self


class Money(BaseModel):
    amount_minor: int = Field(ge=0)
    currency: Literal["MXN"]


class ChargeRequest(BaseModel):
    reference: uuid.UUID
    amount: Money
    token: str = Field(min_length=1)


@dataclass
class Charge:
    """Goes on even if the client hangs up: the result exists from `due` onwards."""

    charge_id: str
    reference: str
    amount: int
    result: str
    due: float

    def body(self) -> dict:
        return {"charge_id": self.charge_id, "reference": self.reference, "result": self.result}


settings = Settings()
app = create_app(settings.service_name, log_level=settings.log_level)
charges: OrderedDict[str, Charge] = OrderedDict()
NORMAL = (settings.psp_delay_min_ms, settings.psp_delay_max_ms)
DELAYS = {"normal": NORMAL, "down": NORMAL,
          "slow": (settings.psp_slow_delay_min_ms, settings.psp_slow_delay_max_ms)}
faults = {"delay_min_ms": NORMAL[0], "delay_max_ms": NORMAL[1],
          "approval_rate": settings.psp_approval_rate, "mode": "normal"}


def now() -> float:
    return asyncio.get_running_loop().time()


def require_up() -> None:
    if faults["mode"] == "down":
        raise service_unavailable()


@app.post("/psp/charges")
async def charge(body: ChargeRequest):
    require_up()  # before recording: a 503 guarantees that there was no charge
    reference = str(body.reference)
    found = charges.get(reference)
    if found is None:
        # Delay and result are fixed on arrival: changing the failures does not alter charges in progress.
        delay = random.uniform(faults["delay_min_ms"], faults["delay_max_ms"]) / 1000
        result = "approved" if random.random() < faults["approval_rate"] else "declined"
        found = charges[reference] = Charge(
            str(uuid.uuid4()), reference, body.amount.amount_minor, result, now() + delay)
        if len(charges) > KEEP:
            charges.popitem(last=False)
    elif found.amount != body.amount.amount_minor:
        raise ProblemError(422, "idempotency_key_reuse", "Reference reused")
    await asyncio.sleep(max(0.0, found.due - now()))
    return found.body()


@app.get("/psp/charges/{reference}")
async def read(reference: uuid.UUID, response: Response):
    require_up()
    found = charges.get(str(reference))
    if found is None:
        raise not_found()
    if found.due > now():
        response.status_code = 202
        return {"reference": found.reference, "status": "processing"}
    return found.body()


@app.post("/psp/admin/faults")
async def set_faults(body: Faults):
    """Changes only what is sent. A mode without a delay range restores the mode's own range."""
    if body.mode is not None:
        faults["delay_min_ms"], faults["delay_max_ms"] = DELAYS[body.mode]
    faults.update(body.model_dump(exclude_none=True))
    return faults
