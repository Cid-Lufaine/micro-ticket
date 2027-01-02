"""Accounts: registration, login, renewal, recovery and password change (UC03–UC05)."""
import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ticketguard_common.errors import ProblemError
from ticketguard_common.logs import user_hash
from ticketguard_common.messaging.envelope import Envelope
from ticketguard_common.messaging.sql import add_to_outbox

from . import metrics
from .limits import Window
from .passwords import Passwords
from .settings import Settings
from .tokens import Signer, digest, new_secret

PRODUCER = "auth-service"
log = logging.getLogger("ticketguard.auth")
mail = logging.getLogger("ticketguard.mail")  # SAD 1.2: mails are written to the log

ACCOUNT = "SELECT id, email, password_hash, role, verified_at, identity_verified_at, created_at FROM accounts "


def invalid_credentials() -> ProblemError:
    return ProblemError(401, "invalid_credentials", "Invalid credentials",
                        "The email or the password is not correct.")


def invalid_refresh() -> ProblemError:
    return ProblemError(401, "invalid_refresh_token", "Invalid refresh token",
                        "The session ended; log in again.")


def normalize(email: str) -> str:
    return email.strip().lower()


def iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def present(account) -> dict:
    return {"user_id": str(account.id), "email": account.email, "role": account.role,
            "verified": account.verified_at is not None,
            # Simulated check of the profile (IMP-59): it gives no permission, so it is not in the token.
            "identity_verified_at": iso(account.identity_verified_at) if account.identity_verified_at else None}


class AccountService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], signer: Signer,
                 passwords: Passwords, s: Settings):
        self.sessions, self.signer, self.passwords, self.s = sessions, signer, passwords, s
        self.login_failures = Window("login", s.login_failures_max, s.login_failures_window_sec)
        self.login_attempts = Window("login", s.login_attempts_max, s.login_attempts_window_sec)
        self.reset_requests = Window("password_reset", s.reset_requests_max,
                                     s.reset_requests_window_sec)

    # --- Registration (UC03) ---------------------------------------------------------

    async def register(self, email: str, password: str, *, role: str = "user",
                       verified: bool = True, identity_verified: bool = False) -> dict:
        email = normalize(email)
        password_hash = await self.passwords.hash(password)
        try:
            async with self.sessions.begin() as session:
                account = (await session.execute(text(
                    "INSERT INTO accounts (id, email, password_hash, role, verified_at, identity_verified_at) "
                    "VALUES (:id, :e, :h, :r, CASE WHEN :v THEN clock_timestamp() END, "
                    "CASE WHEN :i THEN clock_timestamp() END) "
                    "RETURNING id, email, role, verified_at, identity_verified_at, created_at"),
                    {"id": uuid.uuid4(), "e": email, "h": password_hash, "r": role,
                     "v": verified, "i": identity_verified})).one()
                await add_to_outbox(session, Envelope(type="user.registered", producer=PRODUCER, data={
                    "user_id": str(account.id), "email": account.email, "role": account.role,
                    "registered_at": iso(account.created_at)}))
                if identity_verified:
                    await self._announce_identity(session, account)
        except IntegrityError as exc:
            if "uq_accounts_email" in str(exc.orig):
                raise ProblemError(409, "email_taken", "Email already registered") from exc
            raise
        metrics.REGISTRATIONS.inc()
        if verified:  # verification is taken as done (SAD 1.2); the mail stays in the log
            mail.info("Simulated mail (verification) to %s: account verified", email,
                      extra={"user_hash": user_hash(str(account.id))})
        return present(account)

    # --- Simulated email and ID check (IMP-59) -----------------------------------------

    @staticmethod
    async def _announce_identity(session: AsyncSession, account) -> None:
        await add_to_outbox(session, Envelope(type="user.identity_changed", producer=PRODUCER, data={
            "user_id": str(account.id), "identity_verified": account.identity_verified_at is not None}))

    async def set_identity(self, user_id: str, done: bool) -> dict:
        async with self.sessions.begin() as session:
            account = (await session.execute(text(
                "UPDATE accounts SET identity_verified_at = CASE WHEN :d THEN clock_timestamp() END "
                "WHERE id = :id AND (identity_verified_at IS NOT NULL) <> :d "
                "RETURNING id, email, role, verified_at, identity_verified_at, created_at"),
                {"d": done, "id": user_id})).first()
            if account:
                await self._announce_identity(session, account)
            else:  # it already was like that
                account = (await session.execute(text(ACCOUNT + "WHERE id = :id"), {"id": user_id})).first()
        if account is None:
            raise ProblemError(401, "unauthorized", "Unauthorized", "The account no longer exists.")
        return present(account)

    # --- Session (UC05) -----------------------------------------------------------

    async def _issue(self, session: AsyncSession, account, family: uuid.UUID | None = None) -> dict:
        refresh = new_secret()
        await session.execute(text(
            "INSERT INTO refresh_tokens (id, account_id, family_id, token_hash, expires_at) "
            "VALUES (:id, :a, :f, :h, clock_timestamp() + :ttl)"),
            {"id": uuid.uuid4(), "a": account.id, "f": family or uuid.uuid4(), "h": digest(refresh),
             "ttl": timedelta(seconds=self.s.refresh_ttl_sec)})
        access, ttl = await self.signer.access_token(account)
        return {"access_token": access, "token_type": "Bearer", "expires_in": ttl,
                "refresh_token": refresh, "refresh_expires_in": self.s.refresh_ttl_sec,
                "user": present(account)}

    async def login(self, email: str, password: str) -> dict:
        email = normalize(email)
        self.login_failures.check(email)
        self.login_attempts.hit(email)
        async with self.sessions() as session:
            account = (await session.execute(text(ACCOUNT + "WHERE email = :e"), {"e": email})).first()
        stored = account.password_hash if account else None
        if not await self.passwords.verify(stored, password):
            self.login_failures.add(email)
            metrics.LOGINS.labels("invalid").inc()
            raise invalid_credentials()
        self.login_failures.clear(email)
        async with self.sessions.begin() as session:
            if self.passwords.needs_rehash(stored):
                await session.execute(text("UPDATE accounts SET password_hash = :h WHERE id = :id"),
                                      {"h": await self.passwords.hash(password), "id": account.id})
            tokens = await self._issue(session, account)
        metrics.LOGINS.labels("ok").inc()
        return tokens

    async def refresh(self, token: str) -> dict:
        async with self.sessions.begin() as session:
            row = (await session.execute(text(
                "SELECT id, account_id, family_id, used_at, revoked_at, "
                "expires_at <= clock_timestamp() AS expired FROM refresh_tokens "
                "WHERE token_hash = :h FOR UPDATE"), {"h": digest(token)})).first()
            if row is None or row.revoked_at or row.expired:
                metrics.REFRESHES.labels("invalid").inc()
                raise invalid_refresh()
            if row.used_at:  # an already rotated token used again: the whole family is revoked
                await self._revoke(session, "family_id = :f", f=row.family_id)
                metrics.REFRESHES.labels("reused").inc()
                log.warning("Refresh token reused: family revoked",
                            extra={"user_hash": user_hash(str(row.account_id))})
                reused = True
            else:
                reused = False
                await session.execute(text(
                    "UPDATE refresh_tokens SET used_at = clock_timestamp() WHERE id = :id"),
                    {"id": row.id})
                account = (await session.execute(text(ACCOUNT + "WHERE id = :id"),
                                                 {"id": row.account_id})).one()
                tokens = await self._issue(session, account, row.family_id)
        if reused:  # outside the transaction: the revocation is committed
            raise invalid_refresh()
        metrics.REFRESHES.labels("ok").inc()
        return tokens

    async def logout(self, token: str) -> None:
        async with self.sessions.begin() as session:
            family = (await session.execute(text(
                "SELECT family_id FROM refresh_tokens WHERE token_hash = :h"),
                {"h": digest(token)})).scalar()
            if family:
                await self._revoke(session, "family_id = :f", f=family)

    @staticmethod
    async def _revoke(session: AsyncSession, where: str, **args) -> None:
        """`where` is always a constant of this module."""
        await session.execute(text(
            f"UPDATE refresh_tokens SET revoked_at = clock_timestamp() "
            f"WHERE {where} AND revoked_at IS NULL"), args)

    # --- Password recovery and change (UC04) --------------------------------------

    async def request_reset(self, email: str) -> None:
        """Always 202: the answer does not reveal whether the email exists."""
        email = normalize(email)
        self.reset_requests.hit(email)
        token = new_secret()
        async with self.sessions.begin() as session:
            account = (await session.execute(text("SELECT id FROM accounts WHERE email = :e"),
                                             {"e": email})).first()
            if account is None:
                return
            await session.execute(text(
                "INSERT INTO password_resets (token_hash, account_id, expires_at) "
                "VALUES (:h, :a, clock_timestamp() + :ttl)"),
                {"h": digest(token), "a": account.id, "ttl": timedelta(seconds=self.s.reset_ttl_sec)})
        mail.info("Simulated mail (recovery) to %s: %s/reset.html?token=%s",
                  email, self.s.public_url, token, extra={"user_hash": user_hash(str(account.id))})

    async def confirm_reset(self, token: str, password: str) -> None:
        password_hash = await self.passwords.hash(password)
        async with self.sessions.begin() as session:
            account = (await session.execute(text(
                "UPDATE password_resets SET used_at = clock_timestamp() "
                "WHERE token_hash = :h AND used_at IS NULL AND expires_at > clock_timestamp() "
                "RETURNING account_id"), {"h": digest(token)})).scalar()
            if account is None:  # expired, used or invented: the same answer
                raise ProblemError(410, "token_expired", "Reset link expired",
                                   "The link is no longer valid; request a new one.")
            await self._set_password(session, account, password_hash)

    async def change_password(self, user_id: str, current: str, password: str) -> None:
        async with self.sessions() as session:
            account = (await session.execute(text(ACCOUNT + "WHERE id = :id"), {"id": user_id})).first()
        if account is None or not await self.passwords.verify(account.password_hash, current):
            raise invalid_credentials()
        password_hash = await self.passwords.hash(password)
        async with self.sessions.begin() as session:
            await self._set_password(session, account.id, password_hash)

    async def _set_password(self, session: AsyncSession, account_id, password_hash: str) -> None:
        await session.execute(text(
            "UPDATE accounts SET password_hash = :h, password_changed_at = clock_timestamp() "
            "WHERE id = :id"), {"h": password_hash, "id": account_id})
        # Every session ends, and so do the pending recovery links.
        await self._revoke(session, "account_id = :a", a=account_id)
        await session.execute(text(
            "UPDATE password_resets SET used_at = clock_timestamp() "
            "WHERE account_id = :a AND used_at IS NULL"), {"a": account_id})
        log.info("Password changed", extra={"user_hash": user_hash(str(account_id))})

    # --- Clean-up ------------------------------------------------------------------

    async def cleanup(self) -> None:
        async with self.sessions.begin() as session:
            for table in ("refresh_tokens", "password_resets"):
                await session.execute(text(
                    f"DELETE FROM {table} WHERE expires_at < clock_timestamp() - interval '1 day'"))

    async def run_cleanup(self) -> None:
        while True:
            await self.cleanup()
            await asyncio.sleep(self.s.cleanup_interval_sec)
