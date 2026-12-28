"""Argon2id en hilos (argon2-cffi libera el GIL) con un tope de hashes simultáneos (memoria)."""
import asyncio

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from . import metrics
from .settings import Settings


class Passwords:
    def __init__(self, s: Settings):
        self.hasher = PasswordHasher(time_cost=s.argon2_time_cost, memory_cost=s.argon2_memory_kib,
                                     parallelism=s.argon2_parallelism, type=Type.ID)
        self.slots = asyncio.Semaphore(s.hash_concurrency)
        # Para un correo inexistente: el mismo trabajo que una verificación real.
        self.dummy = self.hasher.hash("contraseña que nadie tiene")

    async def _run(self, fn, *args):
        async with self.slots:
            with metrics.HASH.time():
                return await asyncio.to_thread(fn, *args)

    async def hash(self, password: str) -> str:
        return await self._run(self.hasher.hash, password)

    async def verify(self, stored: str | None, password: str) -> bool:
        def check() -> bool:
            try:
                return self.hasher.verify(stored or self.dummy, password) and stored is not None
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                return False

        return await self._run(check)

    def needs_rehash(self, stored: str) -> bool:
        return self.hasher.check_needs_rehash(stored)
