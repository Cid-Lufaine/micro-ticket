"""RS256 signing key, access tokens (JWT) and opaque refresh tokens with rotation."""
import asyncio
import hashlib
import json
import secrets
import time
import uuid

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .settings import Settings


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_secret() -> str:
    return secrets.token_urlsafe(32)  # 256 bits


def _generate() -> tuple[str, str, dict]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    kid = uuid.uuid4().hex
    jwk = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True) | {
        "kid": kid, "use": "sig", "alg": "RS256"}
    return kid, pem, jwk


class Signer:
    """The private key exists only in auth-service and its database (SAD 4.5). Created the first time."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], s: Settings):
        self.sessions, self.s = sessions, s
        self.kid: str | None = None
        self.private = None
        self.jwk: dict | None = None
        self.lock = asyncio.Lock()

    async def _load(self) -> None:
        async with self.lock:
            if self.kid:
                return
            async with self.sessions.begin() as session:
                await session.execute(text("SELECT pg_advisory_xact_lock(727462)"))
                row = (await session.execute(text(
                    "SELECT kid, private_pem, public_jwk FROM signing_keys "
                    "ORDER BY created_at DESC LIMIT 1"))).first()
                if row is None:
                    kid, pem, jwk = await asyncio.to_thread(_generate)
                    await session.execute(text(
                        "INSERT INTO signing_keys (kid, private_pem, public_jwk) "
                        "VALUES (:k, :p, CAST(:j AS jsonb))"),
                        {"k": kid, "p": pem, "j": json.dumps(jwk)})
                else:
                    kid, pem, jwk = row
            self.private = serialization.load_pem_private_key(pem.encode(), password=None)
            self.jwk, self.kid = jwk, kid

    async def jwks(self) -> dict:
        await self._load()
        return {"keys": [self.jwk]}

    async def access_token(self, account) -> tuple[str, int]:
        await self._load()
        now = int(time.time())
        user = str(account.id)
        claims = {"iss": self.s.issuer, "sub": user, "user_id": user, "role": account.role,
                  "verified": account.verified_at is not None, "iat": now,
                  "exp": now + self.s.access_ttl_sec, "jti": uuid.uuid4().hex}
        token = jwt.encode(claims, self.private, algorithm="RS256", headers={"kid": self.kid})
        return token, self.s.access_ttl_sec
