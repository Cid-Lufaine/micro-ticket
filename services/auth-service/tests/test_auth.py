"""auth-service against real PostgreSQL: accounts, tokens, rotation, recovery, limits and the internal route."""
import asyncio
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from sqlalchemy import text

import app as package
from app.accounts import AccountService
from app.api import install_api
from app.passwords import Passwords
from app.settings import Settings
from app.tokens import Signer
from ticketguard_common.app import create_app
from ticketguard_common import auth as common_auth
from ticketguard_common.auth import current_user, issue_service_token, verified_user
from ticketguard_common.db import install_db_error_handlers, make_engine, make_sessions, upgrade
from ticketguard_common.errors import ProblemError

URL, SECRET = os.environ["TEST_DB_URL"], "s" * 40
PASSWORD = "Sécure-Password1!"
SCHEMAS = [json.loads(p.read_text(encoding="utf-8")) for p in Path("/contracts/events").glob("*.json")]
VALIDATOR, IDENTITY = (Draft202012Validator(
    next(s for s in SCHEMAS if s["title"] == title),
    registry=Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in SCHEMAS),
    format_checker=FormatChecker()) for title in ("user.registered", "user.identity_changed"))


def email():
    return f"person-{uuid.uuid4().hex[:12]}@ticketguard.test"


def service(scope="accounts:seed", audience="auth-service"):
    return {"Authorization": "Bearer " + issue_service_token(
        SECRET, issuer="seeder", audience=audience, scope=scope)}


@pytest.fixture(scope="session", autouse=True)
def schema():
    upgrade(Path(package.__file__).parent / "migrations", URL)


class Mailbox(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())

    def reset_token(self, address):
        for m in reversed(self.messages):
            if address in m and "reset.html?token=" in m:
                return m.rsplit("token=", 1)[1]
        return None


class Api:
    def __init__(self, http, sessions, signer):
        self.http, self.sessions, self.signer = http, sessions, signer

    async def register(self, address, password=PASSWORD):
        return await self.http.post("/v1/auth/register", json={"email": address, "password": password})

    async def login(self, address, password=PASSWORD):
        return await self.http.post("/v1/auth/login", json={"email": address, "password": password})

    async def refresh(self, token):
        return await self.http.post("/v1/auth/refresh", json={"refresh_token": token})

    async def account(self, address=None, password=PASSWORD):
        address = address or email()
        assert (await self.register(address, password)).status_code == 201
        r = await self.login(address, password)
        assert r.status_code == 200, r.text
        return address, r.json()

    async def rows(self, sql, **args):
        async with self.sessions.begin() as s:
            r = await s.execute(text(sql), args)
            return r.all() if r.returns_rows else []


@pytest.fixture
async def make():
    closing = []
    mailbox = Mailbox()
    logging.getLogger("ticketguard.mail").addHandler(mailbox)

    async def build(**overrides):
        s = Settings(database_url=URL, rabbitmq_url="amqp://x", service_token_secret=SECRET, **overrides)
        engine = make_engine(URL, pool_size=10)
        sessions = make_sessions(engine)
        signer = Signer(sessions, s)
        app = create_app("auth-service", log_level="WARNING")
        logging.getLogger("ticketguard.mail").setLevel(logging.INFO)
        install_db_error_handlers(app)
        install_api(app, AccountService(sessions, signer, Passwords(s), s), signer, SECRET)
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://x", timeout=30)
        closing.extend([http.aclose, engine.dispose])
        api = Api(http, sessions, signer)
        api.mail = mailbox
        return api

    yield build
    logging.getLogger("ticketguard.mail").removeHandler(mailbox)
    for c in closing:
        await c()


def problem(r):
    assert r.headers["content-type"].startswith("application/problem+json"), r.text
    return r.json()["code"]


# --- Registration ------------------------------------------------------------------------

async def test_verified_registration_and_user_registered_in_the_outbox(make):
    api = await make()
    address = email()
    r = await api.register(f"  {address.upper()} ")
    assert r.status_code == 201
    account = r.json()
    assert account == {"user_id": account["user_id"], "email": address, "role": "user", "verified": True,
                       "identity_verified_at": None}
    (stored,) = await api.rows("SELECT password_hash FROM accounts WHERE id = :id", id=account["user_id"])
    assert stored.password_hash.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    (row,) = await api.rows("SELECT envelope FROM outbox WHERE envelope->'data'->>'user_id' = :u",
                            u=account["user_id"])
    VALIDATOR.validate(row.envelope)
    assert row.envelope["data"]["email"] == address
    assert any(address in m and "verification" in m for m in api.mail.messages)


async def test_duplicated_email_ignoring_case_and_validations(make):
    api = await make()
    address = email()
    assert (await api.register(address)).status_code == 201
    r = await api.register(address.upper())
    assert r.status_code == 409 and problem(r) == "email_taken"
    for body in (
        {"email": "no-at-sign", "password": PASSWORD},
        {"email": email(), "password": "Short1!Aa"},         # < 10 chars
        {"email": email(), "password": "lowercase-1234!"},   # no uppercase
        {"email": email(), "password": "NoDigitsHere!@"},    # no number
        {"email": email(), "password": "NoSpecial12345"},    # no special char
        {"email": email(), "password": "A1!" + "x" * 126},   # > 128 chars
        {"email": email()},
    ):
        r = await api.http.post("/v1/auth/register", json=body)
        assert r.status_code == 422 and problem(r) == "validation_error", body
    # The validation answer does not return the password that was sent.
    r = await api.http.post("/v1/auth/register", json={"email": "x", "password": "secreta1"})
    assert "secreta1" not in r.text


# --- Login and tokens ----------------------------------------------------------------

async def test_login_issues_an_rs256_jwt_verifiable_with_the_jwks(make):
    api = await make()
    address, tokens = await api.account()
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == 900 and tokens["refresh_expires_in"] == 7 * 86_400
    jwks = (await api.http.get("/.well-known/jwks.json")).json()
    header = jwt.get_unverified_header(tokens["access_token"])
    key = next(k for k in jwks["keys"] if k["kid"] == header["kid"])
    assert header["alg"] == "RS256" and "d" not in key  # only the public part
    claims = jwt.decode(tokens["access_token"], jwt.PyJWK(key).key, algorithms=["RS256"],
                        issuer="ticketguard-auth")
    assert claims["sub"] == claims["user_id"] == tokens["user"]["user_id"]
    assert claims["role"] == "user" and claims["verified"] is True
    assert 895 <= claims["exp"] - time.time() <= 900
    # The other services verify the same token with the published key (M11).
    common_auth.keys.load(jwks)
    user = await current_user(f"Bearer {tokens['access_token']}")
    assert verified_user(user).user_id == tokens["user"]["user_id"]


async def test_invalid_credentials_same_answer(make):
    api = await make()
    address, _ = await api.account()
    wrong, unknown = await api.login(address, "another-password"), await api.login(email())
    assert wrong.status_code == unknown.status_code == 401
    assert problem(wrong) == problem(unknown) == "invalid_credentials"
    assert wrong.json()["detail"] == unknown.json()["detail"]


async def test_the_signing_key_is_kept_between_restarts(make):
    first, second = await make(), await make()
    assert (await first.http.get("/.well-known/jwks.json")).json() == \
           (await second.http.get("/.well-known/jwks.json")).json()


async def test_refresh_rotates_and_reusing_a_used_one_revokes_the_session(make):
    api = await make()
    _, tokens = await api.account()
    r = await api.refresh(tokens["refresh_token"])
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    new = r.json()
    assert new["refresh_token"] != tokens["refresh_token"] and new["access_token"] != tokens["access_token"]
    # The old one was already used: someone copied it. The whole session is closed, the new one too.
    r = await api.refresh(tokens["refresh_token"])
    assert r.status_code == 401 and problem(r) == "invalid_refresh_token"
    assert (await api.refresh(new["refresh_token"])).status_code == 401
    # Other sessions of the same account go on.
    other = (await api.login(tokens["user"]["email"])).json()
    assert (await api.refresh(other["refresh_token"])).status_code == 200


async def test_refresh_expired_invented_and_concurrent(make):
    api = await make()
    _, tokens = await api.account()
    await api.rows("UPDATE refresh_tokens SET expires_at = clock_timestamp() - interval '1 s' "
                   "WHERE account_id = :a", a=tokens["user"]["user_id"])
    assert (await api.refresh(tokens["refresh_token"])).status_code == 401
    assert (await api.refresh("x" * 43)).status_code == 401
    _, tokens = await api.account()
    results = await asyncio.gather(*(api.refresh(tokens["refresh_token"]) for _ in range(5)))
    assert sorted(r.status_code for r in results) == [200, 401, 401, 401, 401]


async def test_logout_revokes_the_session(make):
    api = await make()
    _, tokens = await api.account()
    for _ in range(2):  # idempotente
        assert (await api.http.post("/v1/auth/logout",
                                    json={"refresh_token": tokens["refresh_token"]})).status_code == 204
    assert (await api.refresh(tokens["refresh_token"])).status_code == 401
    assert (await api.http.post("/v1/auth/logout", json={"refresh_token": "y" * 43})).status_code == 204


# --- Password recovery and change ----------------------------------------------------

async def test_recovery_with_a_single_use_link(make):
    api = await make()
    address, tokens = await api.account()
    unknown = await api.http.post("/v1/auth/password-reset", json={"email": email()})
    assert unknown.status_code == 202 and unknown.content == b""
    assert (await api.http.post("/v1/auth/password-reset", json={"email": address})).status_code == 202
    token = api.mail.reset_token(address)
    assert token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
    body = {"token": token, "password": "Néw-Password1!"}
    assert (await api.http.post("/v1/auth/password-reset/confirm", json=body)).status_code == 204
    assert (await api.login(address)).status_code == 401
    assert (await api.login(address, "Néw-Password1!")).status_code == 200
    assert (await api.refresh(tokens["refresh_token"])).status_code == 401  # sessions closed
    r = await api.http.post("/v1/auth/password-reset/confirm", json=body)
    assert r.status_code == 410 and problem(r) == "token_expired"
    r = await api.http.post("/v1/auth/password-reset/confirm",
                            json={"token": "z" * 43, "password": "Another-Password2!"})
    assert r.status_code == 410


async def test_expired_link_and_old_links_after_a_change(make):
    api = await make()
    address, _ = await api.account()
    await api.http.post("/v1/auth/password-reset", json={"email": address})
    old = api.mail.reset_token(address)
    await api.http.post("/v1/auth/password-reset", json={"email": address})
    fresh = api.mail.reset_token(address)
    await api.rows("UPDATE password_resets SET expires_at = clock_timestamp() - interval '1 s' "
                   "WHERE token_hash = encode(sha256(convert_to(:t, 'UTF8')), 'hex')", t=old)
    r = await api.http.post("/v1/auth/password-reset/confirm", json={"token": old, "password": "Fresh-Password1!"})
    assert r.status_code == 410
    assert (await api.http.post("/v1/auth/password-reset/confirm",
                                json={"token": fresh, "password": "Fresh-Password1!"})).status_code == 204


async def test_password_change(make):
    api = await make()
    address, tokens = await api.account()
    auth = {"Authorization": f"Bearer {tokens['access_token']}"}
    r = await api.http.post("/v1/auth/password", headers=auth,
                            json={"current_password": "wrong", "password": "Néw-Password1!"})
    assert r.status_code == 401 and problem(r) == "invalid_credentials"
    r = await api.http.post("/v1/auth/password", headers=auth,
                            json={"current_password": PASSWORD, "password": "weakpassword"})
    assert r.status_code == 422
    r = await api.http.post("/v1/auth/password", headers=auth,
                            json={"current_password": PASSWORD, "password": "Néw-Password1!"})
    assert r.status_code == 204
    assert (await api.refresh(tokens["refresh_token"])).status_code == 401
    assert (await api.login(address, "Néw-Password1!")).status_code == 200


async def test_password_change_needs_a_token_signed_by_auth(make):
    api = await make()
    _, tokens = await api.account()
    body = {"current_password": PASSWORD, "password": "Néw-Password1!"}
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(jwt.decode(tokens["access_token"], options={"verify_signature": False}),
                        other, algorithm="RS256")
    expired = jwt.encode({"sub": tokens["user"]["user_id"], "iss": "ticketguard-auth",
                          "exp": int(time.time()) - 5}, api.signer.private, algorithm="RS256")
    for headers in ({}, {"Authorization": f"Bearer {forged}"}, {"Authorization": f"Bearer {expired}"},
                    {"Authorization": "Basic abc"}):
        r = await api.http.post("/v1/auth/password", headers=headers, json=body)
        assert r.status_code == 401 and problem(r) == "unauthorized", headers


# --- Limits --------------------------------------------------------------------------

async def test_five_failures_block_the_email_with_429(make):
    api = await make()
    address, _ = await api.account()
    for _ in range(5):
        assert (await api.login(address, "wrong-password")).status_code == 401
    r = await api.login(address)  # even if it is the right one now
    assert r.status_code == 429 and problem(r) == "too_many_requests"
    assert 1 <= int(r.headers["retry-after"]) <= 900
    other, _ = await api.account()  # another account is not affected
    assert (await api.login(other)).status_code == 200


async def test_a_right_login_resets_the_failures_and_cap_per_minute(make):
    api = await make(login_attempts_max=8)
    address, _ = await api.account()  # 1 attempt
    for _ in range(4):
        assert (await api.login(address, "wrong-password")).status_code == 401
    assert (await api.login(address)).status_code == 200
    assert (await api.login(address, "wrong-password")).status_code == 401  # 7
    assert (await api.login(address)).status_code == 200  # 8
    assert (await api.login(address)).status_code == 429


async def test_recovery_limited_per_email(make):
    api = await make()
    address = email()  # even if it does not exist: the answer does not reveal it
    for _ in range(3):
        assert (await api.http.post("/v1/auth/password-reset", json={"email": address})).status_code == 202
    r = await api.http.post("/v1/auth/password-reset", json={"email": address})
    assert r.status_code == 429 and "retry-after" in r.headers


# --- Internal route of the seeder ----------------------------------------------------

async def test_internal_route_creates_an_artist(make):
    api = await make()
    body = {"email": email(), "password": PASSWORD, "role": "artist"}
    assert (await api.http.post("/internal/v1/accounts", json=body, headers=service())).status_code == 201
    assert (await api.login(body["email"])).json()["user"]["role"] == "artist"


async def test_seeded_account_with_the_simulated_identity_check_done(make):
    api = await make()
    body = {"email": email(), "password": PASSWORD, "identity_verified": True}
    created = await api.http.post("/internal/v1/accounts", json=body, headers=service())
    assert created.status_code == 201 and created.json()["identity_verified_at"]
    tokens = (await api.login(body["email"])).json()
    assert tokens["user"]["identity_verified_at"] == created.json()["identity_verified_at"]
    # Not a permission: the token does not carry it and the public registration cannot ask for it.
    assert "identity_verified_at" not in jwt.decode(tokens["access_token"], options={"verify_signature": False})
    r = await api.http.post("/v1/auth/register", json=body | {"email": email()})
    assert r.status_code == 201 and r.json()["identity_verified_at"] is None


async def test_the_simulated_check_is_recorded_once_and_can_be_undone(make):
    api = await make()
    address = email()
    user = (await api.register(address)).json()["user_id"]
    headers = {"Authorization": f"Bearer {(await api.login(address)).json()['access_token']}"}
    path = "/v1/auth/identity-verification"
    assert (await api.http.put(path)).status_code == 401
    first = await api.http.put(path, headers=headers)
    assert first.status_code == 200 and first.json()["identity_verified_at"]
    assert (await api.http.put(path, headers=headers)).json() == first.json()  # repeated: nothing changes
    assert (await api.login(address)).json()["user"] == first.json()
    assert (await api.http.delete(path, headers=headers)).json()["identity_verified_at"] is None
    rows = await api.rows("SELECT envelope FROM outbox WHERE type = 'user.identity_changed' "
                          "AND envelope->'data'->>'user_id' = :u ORDER BY id", u=user)
    for row in rows:
        IDENTITY.validate(row.envelope)
    assert [r.envelope["data"]["identity_verified"] for r in rows] == [True, False]


async def test_internal_route_creates_a_manager_and_an_unverified_account(make):
    api = await make()
    body = {"email": email(), "password": PASSWORD, "role": "manager"}
    assert (await api.http.post("/internal/v1/accounts", json=body)).status_code == 401
    r = await api.http.post("/internal/v1/accounts", json=body, headers=service(scope="payments:write"))
    assert r.status_code == 403 and problem(r) == "insufficient_scope"
    r = await api.http.post("/internal/v1/accounts", json=body, headers=service(audience="payment-service"))
    assert r.status_code == 401
    r = await api.http.post("/internal/v1/accounts", json=body, headers=service())
    assert r.status_code == 201 and r.json()["role"] == "manager"
    assert (await api.login(body["email"])).json()["user"]["role"] == "manager"

    pending = {"email": email(), "password": PASSWORD, "verified": False}
    assert (await api.http.post("/internal/v1/accounts", json=pending, headers=service())).status_code == 201
    tokens = (await api.login(pending["email"])).json()
    claims = jwt.decode(tokens["access_token"], options={"verify_signature": False})
    assert claims["verified"] is False and claims["role"] == "user"
    # R2: queue and reservation reject the unverified account.
    common_auth.keys.load((await api.http.get("/.well-known/jwks.json")).json())
    with pytest.raises(ProblemError) as err:
        verified_user(await current_user(f"Bearer {tokens['access_token']}"))
    assert err.value.code == "account_not_verified"
    # The role cannot be asked for on the public route.
    r = await api.http.post("/v1/auth/register", json=body | {"email": email()})
    assert r.status_code == 201 and r.json()["role"] == "user"


async def test_cleanup_deletes_what_expired_over_a_day_ago(make):
    api = await make()
    _, tokens = await api.account()
    user = tokens["user"]["user_id"]
    await api.rows("UPDATE refresh_tokens SET expires_at = clock_timestamp() - interval '2 days' "
                   "WHERE account_id = :a", a=user)
    s = Settings(database_url=URL, rabbitmq_url="amqp://x", service_token_secret=SECRET)
    await AccountService(api.sessions, api.signer, Passwords(s), s).cleanup()
    assert await api.rows("SELECT 1 FROM refresh_tokens WHERE account_id = :a", a=user) == []
