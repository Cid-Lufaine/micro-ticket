"""application/problem+json errors (RFC 9457) with a stable `code`."""
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .context import current_correlation_id

TYPE_BASE = "https://ticketguard.example/errors/"


class ProblemError(Exception):
    def __init__(
        self, status: int, code: str, title: str, detail: str = "",
        *, retry_after: int | None = None, **extra: Any,
    ):
        super().__init__(code)
        self.status, self.code, self.title = status, code, title
        self.detail = detail or title
        self.retry_after, self.extra = retry_after, extra


def not_found(detail: str = "") -> ProblemError:
    """Also for someone else's resources: 404, never 403."""
    return ProblemError(404, "not_found", "Resource not found", detail)


def service_unavailable(retry_after: int = 1) -> ProblemError:
    return ProblemError(503, "service_unavailable", "Service unavailable", retry_after=retry_after)


def problem_response(exc: ProblemError, headers: dict[str, str] | None = None) -> JSONResponse:
    body = {
        **exc.extra,
        "type": TYPE_BASE + exc.code, "title": exc.title, "status": exc.status,
        "code": exc.code, "detail": exc.detail, "request_id": current_correlation_id(),
    }
    headers = dict(headers or {})
    if exc.retry_after is not None:
        body["retry_after"] = exc.retry_after
        headers["Retry-After"] = str(exc.retry_after)
    if exc.status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        jsonable_encoder(body), exc.status, headers, media_type="application/problem+json")


_HTTP_CODES = {
    400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found",
    405: "method_not_allowed", 429: "too_many_requests", 503: "service_unavailable",
}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ProblemError)
    async def _problem(_: Request, exc: ProblemError):
        return problem_response(exc)

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException):
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        return problem_response(
            ProblemError(exc.status_code, code, str(exc.detail)), dict(exc.headers or {}))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        missing = [e["loc"][1] for e in exc.errors()
                   if e["type"] == "missing" and e["loc"][0] == "header"]
        if missing:
            return problem_response(ProblemError(
                400, "missing_header", "Missing header", f"Header {missing[0]} is required."))
        # `input` is not returned: it could hold sensitive data.
        errors = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return problem_response(ProblemError(
            422, "validation_error", "Invalid request", "The request is not valid.", errors=errors))
