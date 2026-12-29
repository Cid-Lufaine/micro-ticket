"""For tests only: importing it makes this process trust a key created here, and `user_token` signs with it."""
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from . import auth

KID = "test"
_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
auth.keys.load({"keys": [RSAAlgorithm.to_jwk(_key.public_key(), as_dict=True) | {"kid": KID, "alg": "RS256"}]})


def user_token(user: str | None = None, *, role: str | None = "user", verified=True, ttl_sec: float = 600,
               key=None, kid: str = KID, **claims) -> str:
    """Claims given as None are left out."""
    now = time.time()
    claims = {"iss": auth.ISSUER, "user_id": user, "role": role, "verified": verified, "iat": int(now),
              "exp": int(now + ttl_sec)} | claims
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key or _key, algorithm="RS256",
                      headers={"kid": kid})
