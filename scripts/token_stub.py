"""Tokens of invented users for the load tests and the stubs, signed with auth-service's real key (M11).

  bash scripts/run.sh token --user user-0001
  bash scripts/run.sh token --user <uuid> --unverified | --expired | --role manager

The key comes in TOKEN_SIGNING_KEY ("kid:base64 of the PEM"), which scripts/signing-key.sh reads from auth-db.
"""
import argparse
import base64
import functools
import os
import sys
import time
import uuid

import jwt
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from stubkit import stable_id
from ticketguard_common.auth import ISSUER


@functools.cache
def signing_key():
    kid, _, pem = os.environ.get("TOKEN_SIGNING_KEY", "").partition(":")
    if not pem:
        sys.exit("TOKEN_SIGNING_KEY is missing: start this through scripts/run.sh or tests/load/run.sh")
    return kid, load_pem_private_key(base64.b64decode(pem), password=None)


def user_id(value: str) -> str:
    """Accepts a UUID or a name of the seed (user-0001, manager-1, unverified-1)."""
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return stable_id(value)


def make_token(user: str, *, role: str = "user", verified: bool = True,
               ttl_sec: int = 43_200) -> str:
    kid, key = signing_key()
    now = int(time.time())
    return jwt.encode({"iss": ISSUER, "sub": user, "user_id": user, "role": role, "verified": verified, "iat": now,
                       "exp": now + ttl_sec}, key, algorithm="RS256", headers={"kid": kid})


def main() -> None:
    parser = argparse.ArgumentParser(prog="token")
    parser.add_argument("--user", required=True, help="UUID or name of the seed")
    parser.add_argument("--role", choices=["user", "artist", "manager"], default="user")
    parser.add_argument("--ttl", type=int, default=43_200, help="seconds (12 h)")
    parser.add_argument("--unverified", action="store_true")
    parser.add_argument("--expired", action="store_true")
    args = parser.parse_args()
    print(make_token(user_id(args.user), role=args.role, verified=not args.unverified,
                     ttl_sec=-60 if args.expired else args.ttl))


if __name__ == "__main__":
    main()
