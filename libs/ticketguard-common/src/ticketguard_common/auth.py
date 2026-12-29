"""Reading of tokens. The USER token is signed by auth-service with RS256 and verified here with its public key
(SAD 4.5, M11); the SERVICE token, with a shared secret (HS256)."""
import asyncio
import json
import logging
import os
import time
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, Header

from .errors import ProblemError, service_unavailable

log = logging.getLogger("ticketguard.auth")
ISSUER = "ticketguard-auth"


@dataclass(frozen=True)
class User:
    user_id: str
    role: str
    verified: bool


class KeySet:
    """Public keys of auth-service (JWKS), kept in memory: requests do not depend on it being up.

    They are read again when they are `max_age_sec` old, in the background, and when a token brings an unknown key
    (a new one after a rotation), at most once every `cooldown_sec` so that invented tokens cannot flood auth-service.
    """

    def __init__(self, url: str | None, *, max_age_sec: float = 300, cooldown_sec: float = 5):
        self.url, self.max_age, self.cooldown = url, max_age_sec, cooldown_sec
        self.keys: dict[str, object] = {}
        self.read_at = self.tried_at = float("-inf")
        self._task: asyncio.Task | None = None

    def load(self, jwks: dict) -> None:
        self.keys = {k["kid"]: jwt.PyJWK.from_dict(k, algorithm="RS256").key for k in jwks["keys"]}
        self.read_at = time.monotonic()

    def _download(self) -> dict:
        with urllib.request.urlopen(self.url, timeout=2) as r:
            return json.load(r)

    async def _refresh(self) -> None:
        self.tried_at = time.monotonic()
        try:
            self.load(await asyncio.to_thread(self._download))
        except Exception as exc:  # the known keys stay valid
            log.warning("Could not read the public keys of auth-service: %s", type(exc).__name__)

    def _start_refresh(self) -> asyncio.Task | None:
        """The refresh in progress, or a new one; None if there is no address or it was tried just now."""
        if self._task is not None and not self._task.done() and self._task.get_loop() is asyncio.get_running_loop():
            return self._task
        if self.url is None or time.monotonic() - self.tried_at < self.cooldown:
            return None
        self._task = asyncio.create_task(self._refresh())
        return self._task

    async def get(self, kid: str | None):
        """The key, or None if auth-service does not have it. 503 if its keys have never been read."""
        if kid not in self.keys:
            if (task := self._start_refresh()) is not None:
                await asyncio.shield(task)
        elif time.monotonic() - self.read_at > self.max_age:
            self._start_refresh()
        if not self.keys:
            raise service_unavailable(retry_after=2)
        return self.keys.get(kid)


keys = KeySet(os.environ.get("JWKS_URL"))


def _unauthorized(detail: str) -> ProblemError:
    return ProblemError(401, "unauthorized", "Unauthorized", detail)


def _bearer(authorization: str | None) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized("Bearer token required.")
    return token.strip()


async def current_user(authorization: Annotated[str | None, Header()] = None) -> User:
    token = _bearer(authorization)
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256":
            raise _unauthorized("Invalid or expired token.")
        key = await keys.get(header.get("kid"))
        if key is None:
            raise _unauthorized("Invalid or expired token.")
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=ISSUER, options={"require": ["exp", "iss"]})
        user_id = str(uuid.UUID(str(claims.get("user_id") or claims.get("sub"))))
        role = claims["role"]
    except (jwt.PyJWTError, KeyError, ValueError, TypeError) as exc:
        raise _unauthorized("Invalid or expired token.") from exc
    if role not in ("user", "artist", "manager"):
        raise _unauthorized("Invalid role.")
    return User(user_id, role, claims.get("verified") is True)


def verified_user(user: Annotated[User, Depends(current_user)]) -> User:
    """R2: verified accounts only."""
    if not user.verified:
        raise ProblemError(403, "account_not_verified", "Account not verified")
    return user


def regular_user(user: Annotated[User, Depends(current_user)]) -> User:
    """Strict role separation: only regular user accounts can buy tickets or manage friends."""
    if user.role != "user":
        raise ProblemError(403, "forbidden", "User role required",
                           "Only regular user accounts can access buyer or social features.")
    return user


def buyer_user(user: Annotated[User, Depends(regular_user)]) -> User:
    """Strict role separation + R2: verified regular user accounts only."""
    if not user.verified:
        raise ProblemError(403, "account_not_verified", "Account not verified")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
VerifiedUser = Annotated[User, Depends(verified_user)]
RegularUser = Annotated[User, Depends(regular_user)]
BuyerUser = Annotated[User, Depends(buyer_user)]


def issue_service_token(secret: str, *, issuer: str, audience: str, scope: str,
                        ttl_sec: int = 300) -> str:
    now = int(time.time())
    return jwt.encode({"iss": issuer, "aud": audience, "scope": scope,
                       "iat": now, "exp": now + ttl_sec}, secret, algorithm="HS256")


def require_service_scope(secret: str, audience: str, scope: str) -> Callable:
    """Dependency for /internal: requires signature, aud and scope; returns the calling service."""

    def dependency(authorization: Annotated[str | None, Header()] = None) -> str:
        try:
            claims = jwt.decode(_bearer(authorization), secret, algorithms=["HS256"],
                                audience=audience, options={"require": ["exp", "aud", "iss"]})
        except jwt.PyJWTError as exc:
            raise _unauthorized("Invalid service token.") from exc
        if scope not in str(claims.get("scope", "")).split():
            raise ProblemError(403, "insufficient_scope", "Insufficient scope")
        return claims["iss"]

    return dependency
