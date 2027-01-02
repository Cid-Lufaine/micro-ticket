"""Public API of auth-service (SAD 3.2) and the internal route of the seeder."""
import time
from typing import Annotated, Literal

import jwt
from fastapi import APIRouter, Depends, FastAPI, Header, Response
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, Field

from ticketguard_common.auth import require_service_scope
from ticketguard_common.errors import ProblemError

from .accounts import AccountService
from .tokens import Signer

def _check_password(value: str) -> str:
    if (
        len(value) < 10
        or not any(c.isupper() for c in value)
        or not any(c.isdigit() for c in value)
        or not any(not c.isalnum() and not c.isspace() for c in value)
    ):
        raise ValueError(
            "Password must be at least 10 characters and include at least "
            "1 uppercase letter, 1 number, and 1 special character."
        )
    return value


Email = Annotated[str, Field(min_length=3, max_length=254, pattern=r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$")]
Password = Annotated[str, Field(min_length=10, max_length=128), AfterValidator(_check_password)]
SeedPassword = Annotated[str, Field(min_length=8, max_length=128)]
Secret = Annotated[str, Field(min_length=16, max_length=128)]
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class Credentials(BaseModel):
    email: Email
    password: Password


class Login(BaseModel):
    email: Email
    password: Annotated[str, Field(min_length=1, max_length=128)]


class RefreshRequest(BaseModel):
    refresh_token: Secret


class ResetRequest(BaseModel):
    email: Email


class ResetConfirm(BaseModel):
    token: Secret
    password: Password


class PasswordChange(BaseModel):
    current_password: Annotated[str, Field(min_length=1, max_length=128)]
    password: Password


class SeedAccount(BaseModel):
    email: Email
    password: SeedPassword
    role: Literal["user", "artist", "manager"] = "user"
    verified: bool = True
    identity_verified: bool = False  # simulated check of the profile already done (IMP-59)


def _unauthorized(detail: str) -> ProblemError:
    return ProblemError(401, "unauthorized", "Unauthorized", detail)


def install_api(app: FastAPI, accounts: AccountService, signer: Signer, secret: str) -> None:
    router = APIRouter(prefix="/v1/auth")

    async def account_id(authorization: Annotated[str | None, Header()] = None) -> str:
        """auth-service verifies its own tokens with the key it holds."""
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise _unauthorized("Bearer token required.")
        await signer.jwks()  # loads the key
        try:
            claims = jwt.decode(token.strip(), signer.private.public_key(), algorithms=["RS256"],
                                issuer=signer.s.issuer, options={"require": ["exp", "sub"]},
                                leeway=0)
        except jwt.PyJWTError as exc:
            raise _unauthorized("Invalid or expired token.") from exc
        if claims["exp"] <= time.time():
            raise _unauthorized("Token expired.")
        return claims["sub"]

    @router.post("/register", status_code=201)
    async def register(body: Credentials):
        return await accounts.register(body.email, body.password)

    @router.post("/login")
    async def login(body: Login):
        return JSONResponse(await accounts.login(body.email, body.password), headers=NO_STORE)

    @router.post("/refresh")
    async def refresh(body: RefreshRequest):
        return JSONResponse(await accounts.refresh(body.refresh_token), headers=NO_STORE)

    @router.post("/logout", status_code=204)
    async def logout(body: RefreshRequest):
        await accounts.logout(body.refresh_token)
        return Response(status_code=204)

    @router.post("/password-reset", status_code=202)
    async def password_reset(body: ResetRequest):
        await accounts.request_reset(body.email)
        return Response(status_code=202)

    @router.post("/password-reset/confirm", status_code=204)
    async def password_reset_confirm(body: ResetConfirm):
        await accounts.confirm_reset(body.token, body.password)
        return Response(status_code=204)

    @router.post("/password", status_code=204)
    async def change_password(body: PasswordChange, user: Annotated[str, Depends(account_id)]):
        await accounts.change_password(user, body.current_password, body.password)
        return Response(status_code=204)

    @router.put("/identity-verification")
    async def confirm_identity(user: Annotated[str, Depends(account_id)]):
        return JSONResponse(await accounts.set_identity(user, True), headers=NO_STORE)

    @router.delete("/identity-verification")
    async def reset_identity(user: Annotated[str, Depends(account_id)]):
        return JSONResponse(await accounts.set_identity(user, False), headers=NO_STORE)

    app.include_router(router)

    @app.get("/.well-known/jwks.json")
    async def jwks():
        return JSONResponse(await signer.jwks(), headers={"Cache-Control": "public, max-age=300"})

    internal = APIRouter(prefix="/internal/v1/accounts", dependencies=[
        Depends(require_service_scope(secret, "auth-service", "accounts:seed"))])

    @internal.post("", status_code=201)
    async def seed(body: SeedAccount):
        """Manager or unverified accounts for the seeder; api-gateway does not route /internal."""
        return await accounts.register(body.email, body.password, role=body.role,
                                       verified=body.verified, identity_verified=body.identity_verified)

    app.include_router(internal)
