"""Stub de auth-service: genera JWT de prueba. La firma no se verifica en la demo (SAD 4.5).

  bash scripts/run.sh token --user user-0001
  bash scripts/run.sh token --user <uuid> --unverified | --expired | --role manager
"""
import argparse
import time
import uuid

import jwt

from stubkit import stable_id

KEY = "clave-publica-de-demostracion-sin-valor"  # no es un secreto: nadie la verifica


def user_id(value: str) -> str:
    """Acepta un UUID o un nombre del seed (user-0001, manager-1, unverified-1)."""
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return stable_id(value)


def make_token(user: str, *, role: str = "user", verified: bool = True,
               ttl_sec: int = 43_200) -> str:
    now = int(time.time())
    return jwt.encode({"user_id": user, "role": role, "verified": verified, "iat": now,
                       "exp": now + ttl_sec}, KEY, algorithm="HS256")


def main() -> None:
    parser = argparse.ArgumentParser(prog="token")
    parser.add_argument("--user", required=True, help="UUID o nombre del seed")
    parser.add_argument("--role", choices=["user", "manager"], default="user")
    parser.add_argument("--ttl", type=int, default=43_200, help="segundos (12 h)")
    parser.add_argument("--unverified", action="store_true")
    parser.add_argument("--expired", action="store_true")
    args = parser.parse_args()
    print(make_token(user_id(args.user), role=args.role, verified=not args.unverified,
                     ttl_sec=-60 if args.expired else args.ttl))


if __name__ == "__main__":
    main()
