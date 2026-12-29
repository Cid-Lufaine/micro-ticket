"""Adapter of the payment provider (TB4). Tells "not charged" from "not known"."""
import asyncio
import time
import uuid
from enum import StrEnum

import httpx

from . import metrics


class Result(StrEnum):
    APPROVED = "approved"
    DECLINED = "declined"
    NOT_CHARGED = "not_charged"  # never reached the provider
    UNKNOWN = "unknown"          # may have been charged: only the provider knows


class Psp:
    def __init__(self, url: str, timeout: float):
        self.timeout = timeout
        self._http = httpx.AsyncClient(base_url=url, timeout=timeout)

    async def close(self) -> None:
        await self._http.aclose()

    async def charge(self, payment_id: uuid.UUID, amount: int, token: str) -> Result:
        """One attempt, no retries (SAD 4.4)."""
        start = time.perf_counter()
        # 503 and connection refused: the provider did not record the charge.
        result = await self._call("POST", "/psp/charges", {503: Result.NOT_CHARGED},
                                  Result.NOT_CHARGED, json={
                                      "reference": str(payment_id), "token": token,
                                      "amount": {"amount_minor": amount, "currency": "MXN"}})
        metrics.PSP.labels(result).observe(time.perf_counter() - start)
        return result

    async def find(self, payment_id: uuid.UUID) -> Result:
        """Here a provider that is down says nothing about the charge; only a 404 does."""
        return await self._call("GET", f"/psp/charges/{payment_id}", {404: Result.NOT_CHARGED},
                                Result.UNKNOWN)

    async def _call(self, method: str, path: str, codes: dict[int, Result], refused: Result,
                    **kwargs) -> Result:
        try:
            async with asyncio.timeout(self.timeout):
                r = await self._http.request(method, path, **kwargs)
            if r.status_code == 200:
                return Result(r.json()["result"])
            return codes.get(r.status_code, Result.UNKNOWN)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return refused
        except (httpx.HTTPError, TimeoutError, KeyError, ValueError):
            return Result.UNKNOWN
