"""Cliente de payment-service: la única llamada síncrona entre servicios."""
import asyncio
import uuid
from typing import NamedTuple

import httpx

from ticketguard_common.auth import issue_service_token
from ticketguard_common.context import current_correlation_id

from .settings import Settings


class Payment(NamedTuple):
    id: uuid.UUID | None
    status: str  # SUCCEEDED | FAILED | PENDING | REFUNDED
    failure_code: str | None = None

    @property
    def decided(self) -> bool:
        return self.status in ("SUCCEEDED", "FAILED")

    @property
    def platform_failure(self) -> bool:
        return self.status == "FAILED" and self.failure_code != "declined"


# La consulta por clave respondió 404: el cobro no llegó a crearse (S2 6b).
MISSING = Payment(None, "FAILED", "not_found")


class PaymentClient:
    def __init__(self, settings: Settings):
        self.s = settings
        self._http = httpx.AsyncClient(base_url=settings.payment_url,
                                       timeout=settings.payment_timeout_sec)

    async def close(self) -> None:
        await self._http.aclose()

    async def charge(self, order_id: uuid.UUID, amount: int, method: dict) -> Payment | None:
        """Hasta 3 intentos con la misma clave. None: sin respuesta (pudo cobrarse)."""
        body = {"order_id": str(order_id), "payment_method": method,
                "amount": {"amount_minor": amount, "currency": "MXN"}}
        for wait in (0, *self.s.payment_retry_delays_sec):
            await asyncio.sleep(wait)
            r = await self._send("POST", "", json=body, key=order_id)
            if r is not None and r.status_code in (200, 201):
                return _payment(r)
            if r is not None and r.status_code < 500 and r.status_code != 429:
                return None  # error de configuración o de contrato: repetir no lo arregla
        return None

    async def find(self, order_id: uuid.UUID) -> Payment | None:
        r = await self._send("GET", "", params={"idempotency_key": str(order_id)})
        # Solo el 404 de payment cuenta, no el de un proxy.
        if r is not None and r.status_code == 404 and _code(r) == "not_found":
            return MISSING
        return _payment(r) if r is not None and r.status_code == 200 else None

    async def refund(self, payment_id: uuid.UUID) -> bool:
        r = await self._send("POST", f"/{payment_id}/refunds")
        payment = _payment(r) if r is not None and r.status_code == 200 else None
        return payment is not None and payment.status == "REFUNDED"

    async def _send(self, method: str, path: str, key: uuid.UUID | None = None,
                    **kwargs) -> httpx.Response | None:
        token = issue_service_token(self.s.service_token_secret, issuer="reservation-service",
                                    audience="payment-service", scope="payments:write")
        headers = {"Authorization": f"Bearer {token}", "X-Request-ID": current_correlation_id()}
        if key is not None:
            headers["Idempotency-Key"] = str(key)
        try:
            # El timeout de httpx es por fase; este acota el intento completo.
            async with asyncio.timeout(self.s.payment_timeout_sec):
                return await self._http.request(method, f"/internal/v1/payments{path}",
                                                headers=headers, **kwargs)
        except (httpx.HTTPError, TimeoutError):
            return None


def _payment(r: httpx.Response) -> Payment | None:
    try:
        body = r.json()
        return Payment(uuid.UUID(body["id"]), body["status"], body["failure_code"])
    except (ValueError, KeyError, TypeError):
        return None


def _code(r: httpx.Response) -> str | None:
    try:
        return r.json().get("code")
    except (ValueError, AttributeError):
        return None
