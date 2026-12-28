"""Lectura de tokens. La firma del token de USUARIO no se verifica en la demo (SAD 4.5);
la del token de SERVICIO sí (HS256 con secreto compartido)."""
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, Header

from .errors import ProblemError


@dataclass(frozen=True)
class User:
    user_id: str
    role: str
    verified: bool


def _unauthorized(detail: str) -> ProblemError:
    return ProblemError(401, "unauthorized", "Unauthorized", detail)


def _bearer(authorization: str | None) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized("Bearer token required.")
    return token.strip()


def current_user(authorization: Annotated[str | None, Header()] = None) -> User:
    try:
        claims = jwt.decode(_bearer(authorization), options={"verify_signature": False})
        # Con verify_signature=False PyJWT no valida claims: exp se comprueba aquí.
        if float(claims["exp"]) <= time.time():
            raise _unauthorized("Token expired.")
        user_id = str(uuid.UUID(str(claims.get("user_id") or claims.get("sub"))))
        role = claims["role"]
    except (jwt.PyJWTError, KeyError, ValueError, TypeError) as exc:
        raise _unauthorized("Invalid or expired token.") from exc
    if role not in ("user", "manager"):
        raise _unauthorized("Invalid role.")
    return User(user_id, role, claims.get("verified") is True)


def verified_user(user: Annotated[User, Depends(current_user)]) -> User:
    """R2: solo cuentas verificadas."""
    if not user.verified:
        raise ProblemError(403, "account_not_verified", "Account not verified")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
VerifiedUser = Annotated[User, Depends(verified_user)]


def issue_service_token(secret: str, *, issuer: str, audience: str, scope: str,
                        ttl_sec: int = 300) -> str:
    now = int(time.time())
    return jwt.encode({"iss": issuer, "aud": audience, "scope": scope,
                       "iat": now, "exp": now + ttl_sec}, secret, algorithm="HS256")


def require_service_scope(secret: str, audience: str, scope: str) -> Callable:
    """Dependencia para /internal: exige firma, aud y scope; devuelve el servicio emisor."""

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
