"""auth-service contra PostgreSQL real: cuentas, tokens, rotación, recuperación, límites y ruta interna."""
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
PASSWORD = "contraseña-segura"
SCHEMAS = [json.loads(p.read_text(encoding="utf-8")) for p in Path("/contracts/events").glob("*.json")]
VALIDATOR = Draft202012Validator(
    next(s for s in SCHEMAS if s["title"] == "user.registered"),
    registry=Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in SCHEMAS),
    format_checker=FormatChecker())


def email():
    return f"persona-{uuid.uuid4().hex[:12]}@ticketguard.test"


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


# --- Registro ------------------------------------------------------------------------

async def test_registro_verificado_y_user_registered_en_el_outbox(make):
    api = await make()
    address = email()
    r = await api.register(f"  {address.upper()} ")
    assert r.status_code == 201
    account = r.json()
    assert account == {"user_id": account["user_id"], "email": address, "role": "user", "verified": True}
    (stored,) = await api.rows("SELECT password_hash FROM accounts WHERE id = :id", id=account["user_id"])
    assert stored.password_hash.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    (row,) = await api.rows("SELECT envelope FROM outbox WHERE envelope->'data'->>'user_id' = :u",
                            u=account["user_id"])
    VALIDATOR.validate(row.envelope)
    assert row.envelope["data"]["email"] == address
    assert any(address in m and "verificación" in m for m in api.mail.messages)


async def test_correo_duplicado_sin_importar_mayusculas_y_validaciones(make):
    api = await make()
    address = email()
    assert (await api.register(address)).status_code == 201
    r = await api.register(address.upper())
    assert r.status_code == 409 and problem(r) == "email_taken"
    for body in ({"email": "sin-arroba", "password": PASSWORD}, {"email": email(), "password": "corta"},
                 {"email": email(), "password": "x" * 129}, {"email": email()}):
        r = await api.http.post("/v1/auth/register", json=body)
        assert r.status_code == 422 and problem(r) == "validation_error", body
    # La respuesta de validación no devuelve la contraseña enviada.
    r = await api.http.post("/v1/auth/register", json={"email": "x", "password": "secreta1"})
    assert "secreta1" not in r.text


# --- Inicio de sesión y tokens -------------------------------------------------------

async def test_login_emite_jwt_rs256_verificable_con_el_jwks(make):
    api = await make()
    address, tokens = await api.account()
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == 900 and tokens["refresh_expires_in"] == 7 * 86_400
    jwks = (await api.http.get("/.well-known/jwks.json")).json()
    header = jwt.get_unverified_header(tokens["access_token"])
    key = next(k for k in jwks["keys"] if k["kid"] == header["kid"])
    assert header["alg"] == "RS256" and "d" not in key  # solo la parte pública
    claims = jwt.decode(tokens["access_token"], jwt.PyJWK(key).key, algorithms=["RS256"],
                        issuer="ticketguard-auth")
    assert claims["sub"] == claims["user_id"] == tokens["user"]["user_id"]
    assert claims["role"] == "user" and claims["verified"] is True
    assert 895 <= claims["exp"] - time.time() <= 900
    # The other services verify the same token with the published key (M11).
    common_auth.keys.load(jwks)
    user = await current_user(f"Bearer {tokens['access_token']}")
    assert verified_user(user).user_id == tokens["user"]["user_id"]


async def test_credenciales_invalidas_misma_respuesta(make):
    api = await make()
    address, _ = await api.account()
    wrong, unknown = await api.login(address, "otra-contraseña"), await api.login(email())
    assert wrong.status_code == unknown.status_code == 401
    assert problem(wrong) == problem(unknown) == "invalid_credentials"
    assert wrong.json()["detail"] == unknown.json()["detail"]


async def test_la_clave_de_firma_se_conserva_entre_reinicios(make):
    first, second = await make(), await make()
    assert (await first.http.get("/.well-known/jwks.json")).json() == \
           (await second.http.get("/.well-known/jwks.json")).json()


async def test_refresh_rota_y_reutilizar_uno_usado_revoca_la_sesion(make):
    api = await make()
    _, tokens = await api.account()
    r = await api.refresh(tokens["refresh_token"])
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    new = r.json()
    assert new["refresh_token"] != tokens["refresh_token"] and new["access_token"] != tokens["access_token"]
    # El viejo ya se usó: alguien lo copió. Se cierra toda la sesión, también el nuevo.
    r = await api.refresh(tokens["refresh_token"])
    assert r.status_code == 401 and problem(r) == "invalid_refresh_token"
    assert (await api.refresh(new["refresh_token"])).status_code == 401
    # Otras sesiones de la misma cuenta siguen.
    other = (await api.login(tokens["user"]["email"])).json()
    assert (await api.refresh(other["refresh_token"])).status_code == 200


async def test_refresh_vencido_inventado_y_concurrente(make):
    api = await make()
    _, tokens = await api.account()
    await api.rows("UPDATE refresh_tokens SET expires_at = clock_timestamp() - interval '1 s' "
                   "WHERE account_id = :a", a=tokens["user"]["user_id"])
    assert (await api.refresh(tokens["refresh_token"])).status_code == 401
    assert (await api.refresh("x" * 43)).status_code == 401
    _, tokens = await api.account()
    results = await asyncio.gather(*(api.refresh(tokens["refresh_token"]) for _ in range(5)))
    assert sorted(r.status_code for r in results) == [200, 401, 401, 401, 401]


async def test_logout_revoca_la_sesion(make):
    api = await make()
    _, tokens = await api.account()
    for _ in range(2):  # idempotente
        assert (await api.http.post("/v1/auth/logout",
                                    json={"refresh_token": tokens["refresh_token"]})).status_code == 204
    assert (await api.refresh(tokens["refresh_token"])).status_code == 401
    assert (await api.http.post("/v1/auth/logout", json={"refresh_token": "y" * 43})).status_code == 204


# --- Recuperación y cambio de contraseña ---------------------------------------------

async def test_recuperacion_con_enlace_de_un_solo_uso(make):
    api = await make()
    address, tokens = await api.account()
    unknown = await api.http.post("/v1/auth/password-reset", json={"email": email()})
    assert unknown.status_code == 202 and unknown.content == b""
    assert (await api.http.post("/v1/auth/password-reset", json={"email": address})).status_code == 202
    token = api.mail.reset_token(address)
    assert token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
    body = {"token": token, "password": "nueva-contraseña"}
    assert (await api.http.post("/v1/auth/password-reset/confirm", json=body)).status_code == 204
    assert (await api.login(address)).status_code == 401
    assert (await api.login(address, "nueva-contraseña")).status_code == 200
    assert (await api.refresh(tokens["refresh_token"])).status_code == 401  # sesiones cerradas
    r = await api.http.post("/v1/auth/password-reset/confirm", json=body)
    assert r.status_code == 410 and problem(r) == "token_expired"
    r = await api.http.post("/v1/auth/password-reset/confirm",
                            json={"token": "z" * 43, "password": "otra-contraseña"})
    assert r.status_code == 410


async def test_enlace_vencido_y_enlaces_viejos_tras_cambiar(make):
    api = await make()
    address, _ = await api.account()
    await api.http.post("/v1/auth/password-reset", json={"email": address})
    old = api.mail.reset_token(address)
    await api.http.post("/v1/auth/password-reset", json={"email": address})
    fresh = api.mail.reset_token(address)
    await api.rows("UPDATE password_resets SET expires_at = clock_timestamp() - interval '1 s' "
                   "WHERE token_hash = encode(sha256(convert_to(:t, 'UTF8')), 'hex')", t=old)
    r = await api.http.post("/v1/auth/password-reset/confirm", json={"token": old, "password": "nueva-1234"})
    assert r.status_code == 410
    assert (await api.http.post("/v1/auth/password-reset/confirm",
                                json={"token": fresh, "password": "nueva-1234"})).status_code == 204


async def test_cambio_de_contrasena(make):
    api = await make()
    address, tokens = await api.account()
    auth = {"Authorization": f"Bearer {tokens['access_token']}"}
    r = await api.http.post("/v1/auth/password", headers=auth,
                            json={"current_password": "equivocada", "password": "nueva-contraseña"})
    assert r.status_code == 401 and problem(r) == "invalid_credentials"
    r = await api.http.post("/v1/auth/password", headers=auth,
                            json={"current_password": PASSWORD, "password": "corta"})
    assert r.status_code == 422
    r = await api.http.post("/v1/auth/password", headers=auth,
                            json={"current_password": PASSWORD, "password": "nueva-contraseña"})
    assert r.status_code == 204
    assert (await api.refresh(tokens["refresh_token"])).status_code == 401
    assert (await api.login(address, "nueva-contraseña")).status_code == 200


async def test_cambio_de_contrasena_exige_un_token_firmado_por_auth(make):
    api = await make()
    _, tokens = await api.account()
    body = {"current_password": PASSWORD, "password": "nueva-contraseña"}
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(jwt.decode(tokens["access_token"], options={"verify_signature": False}),
                        other, algorithm="RS256")
    expired = jwt.encode({"sub": tokens["user"]["user_id"], "iss": "ticketguard-auth",
                          "exp": int(time.time()) - 5}, api.signer.private, algorithm="RS256")
    for headers in ({}, {"Authorization": f"Bearer {forged}"}, {"Authorization": f"Bearer {expired}"},
                    {"Authorization": "Basic abc"}):
        r = await api.http.post("/v1/auth/password", headers=headers, json=body)
        assert r.status_code == 401 and problem(r) == "unauthorized", headers


# --- Límites -------------------------------------------------------------------------

async def test_cinco_fallos_bloquean_el_correo_con_429(make):
    api = await make()
    address, _ = await api.account()
    for _ in range(5):
        assert (await api.login(address, "equivocada")).status_code == 401
    r = await api.login(address)  # aunque ahora sea la correcta
    assert r.status_code == 429 and problem(r) == "too_many_requests"
    assert 1 <= int(r.headers["retry-after"]) <= 900
    other, _ = await api.account()  # otra cuenta no se ve afectada
    assert (await api.login(other)).status_code == 200


async def test_un_login_correcto_reinicia_los_fallos_y_tope_por_minuto(make):
    api = await make(login_attempts_max=8)
    address, _ = await api.account()  # 1 intento
    for _ in range(4):
        assert (await api.login(address, "equivocada")).status_code == 401
    assert (await api.login(address)).status_code == 200
    assert (await api.login(address, "equivocada")).status_code == 401  # 7
    assert (await api.login(address)).status_code == 200  # 8
    assert (await api.login(address)).status_code == 429


async def test_recuperacion_limitada_por_correo(make):
    api = await make()
    address = email()  # aunque no exista: la respuesta no lo revela
    for _ in range(3):
        assert (await api.http.post("/v1/auth/password-reset", json={"email": address})).status_code == 202
    r = await api.http.post("/v1/auth/password-reset", json={"email": address})
    assert r.status_code == 429 and "retry-after" in r.headers


# --- Ruta interna del seeder ---------------------------------------------------------

async def test_ruta_interna_crea_manager_y_cuenta_sin_verificar(make):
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
    # R2: queue y reservation rechazan la cuenta sin verificar.
    common_auth.keys.load((await api.http.get("/.well-known/jwks.json")).json())
    with pytest.raises(ProblemError) as err:
        verified_user(await current_user(f"Bearer {tokens['access_token']}"))
    assert err.value.code == "account_not_verified"
    # No se puede pedir el rol por la ruta pública.
    r = await api.http.post("/v1/auth/register", json=body | {"email": email()})
    assert r.status_code == 201 and r.json()["role"] == "user"


async def test_limpieza_borra_lo_vencido_hace_mas_de_un_dia(make):
    api = await make()
    _, tokens = await api.account()
    user = tokens["user"]["user_id"]
    await api.rows("UPDATE refresh_tokens SET expires_at = clock_timestamp() - interval '2 days' "
                   "WHERE account_id = :a", a=user)
    s = Settings(database_url=URL, rabbitmq_url="amqp://x", service_token_secret=SECRET)
    await AccountService(api.sessions, api.signer, Passwords(s), s).cleanup()
    assert await api.rows("SELECT 1 FROM refresh_tokens WHERE account_id = :a", a=user) == []
