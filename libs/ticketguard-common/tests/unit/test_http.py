import asyncio
import json
import logging
import time
import uuid
from typing import Annotated

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, Header
from fastapi.testclient import TestClient

from ticketguard_common.app import create_app
from ticketguard_common.auth import (CurrentUser, VerifiedUser, issue_service_token,
                                     require_service_scope)
from ticketguard_common.errors import ProblemError
from ticketguard_common.logs import JsonFormatter, user_hash
from ticketguard_common import auth
from ticketguard_common.testing import KID, user_token

SECRET = "secreto-de-prueba-de-al-menos-32-bytes"
UID = str(uuid.uuid4())


def token(**over):
    return user_token(over.pop("user_id", UID), **over)


OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CLAIMS = {"iss": "ticketguard-auth", "user_id": UID, "role": "manager", "verified": True, "exp": int(time.time()) + 600}


def bearer(value):
    return {"Authorization": f"Bearer {value}"}


def service(secret=SECRET, audience="payment-service", scope="payments:write", **kw):
    return bearer(issue_service_token(
        secret, issuer="reservation-service", audience=audience, scope=scope, **kw))


@pytest.fixture
def client():
    state = {"ok": True}

    async def check():
        if not state["ok"]:
            raise RuntimeError("caída")

    app = create_app("prueba", checks=[check])
    guard = require_service_scope(SECRET, "payment-service", "payments:write")

    @app.get("/me")
    def me(user: CurrentUser):
        return {"id": user.user_id}

    @app.get("/verified")
    def verified(user: VerifiedUser):
        return {}

    @app.get("/internal")
    def internal(caller: Annotated[str, Depends(guard)]):
        return {"caller": caller}

    @app.get("/boom")
    def boom():
        raise RuntimeError("detalle secreto")

    @app.get("/problem")
    def problem():
        raise ProblemError(503, "queue_full", "Queue full", retry_after=30)

    @app.post("/key")
    def key(idempotency_key: Annotated[uuid.UUID, Header()]):
        return {}

    with TestClient(app) as c:
        c.probe = state
        yield c


def assert_problem(r, status, code):
    assert r.status_code == status
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["code"] == code and body["status"] == status
    assert body["type"].endswith("/" + code)
    assert {"title", "detail", "request_id"} <= body.keys()
    assert body["request_id"] == r.headers["x-request-id"]
    return body


def test_usuario_valido_por_user_id_o_sub(client):
    assert client.get("/me", headers=bearer(token())).json() == {"id": UID}
    assert client.get("/me", headers=bearer(token(user_id=None, sub=UID))).json() == {"id": UID}


@pytest.mark.parametrize("headers", [
    {}, {"Authorization": "Basic abc"}, bearer("basura"), bearer(token(exp=1)),
    bearer(token(exp=None)), bearer(token(user_id="no-uuid")), bearer(token(user_id=None)),
    bearer(token(role=None)), bearer(token(role="root")), service(),
    bearer(token(key=OTHER_KEY)), bearer(token(kid="unknown")), bearer(token(iss="someone-else")), bearer(token(iss=None)),
    bearer(jwt.encode(CLAIMS, "x" * 32, algorithm="HS256", headers={"kid": KID})),
    bearer(jwt.encode(CLAIMS, None, algorithm="none", headers={"kid": KID})),
])
def test_token_de_usuario_invalido(client, headers):
    r = client.get("/me", headers=headers)
    assert_problem(r, 401, "unauthorized")
    assert r.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("value", [False, None, "true", 1])
def test_cuenta_no_verificada(client, value):
    r = client.get("/verified", headers=bearer(token(verified=value)))
    assert_problem(r, 403, "account_not_verified")


async def test_public_keys_are_cached_and_read_again(monkeypatch):
    jwks = {"keys": [jwt.algorithms.RSAAlgorithm.to_jwk(OTHER_KEY.public_key(), as_dict=True)
                     | {"kid": "k1", "alg": "RS256"}]}
    reads, down = [], False

    def download(self):
        reads.append(1)
        if down:
            raise OSError("auth-service is down")
        return jwks

    monkeypatch.setattr(auth.KeySet, "_download", download)
    keys = auth.KeySet("http://auth", max_age_sec=0.05, cooldown_sec=0.1)
    down = True
    with pytest.raises(ProblemError) as e:  # never read: it is not the user's fault
        await keys.get("k1")
    assert e.value.status == 503
    down = False
    await asyncio.sleep(0.11)
    assert all(await asyncio.gather(*(keys.get("k1") for _ in range(20)))) and len(reads) == 2
    for _ in range(20):  # invented keys do not cause one read each
        assert await keys.get("invented") is None
    assert len(reads) == 2
    down = True
    await asyncio.sleep(0.11)
    assert await keys.get("k1") is not None  # old: read again in the background, still valid meanwhile
    await asyncio.sleep(0.05)
    assert len(reads) == 3 and await keys.get("k1") is not None  # auth-service down: sales go on
    jwks["keys"][0]["kid"], down = "k2", False
    await asyncio.sleep(0.11)
    assert await keys.get("k2") is not None and await keys.get("k1") is None  # rotation


def test_token_de_servicio(client):
    assert client.get("/internal", headers=service()).json() == {"caller": "reservation-service"}
    assert_problem(client.get("/internal", headers=service(scope="otro")), 403, "insufficient_scope")
    for bad in (service(secret="y" * 40), service(audience="otro"), service(ttl_sec=-10),
                bearer(token())):
        assert_problem(client.get("/internal", headers=bad), 401, "unauthorized")


def test_errores(client):
    r = client.get("/boom")
    assert "secreto" not in r.text
    assert_problem(r, 500, "internal_error")
    r = client.get("/problem")
    assert assert_problem(r, 503, "queue_full")["retry_after"] == 30
    assert r.headers["retry-after"] == "30"
    assert_problem(client.get("/nada"), 404, "not_found")
    assert_problem(client.post("/key"), 400, "missing_header")
    assert_problem(client.post("/key", headers={"Idempotency-Key": "x"}), 422, "validation_error")


def test_request_id_se_conserva_o_se_genera(client):
    r = client.get("/me", headers={"X-Request-ID": "abc-1"})
    assert r.headers["x-request-id"] == "abc-1"
    for bad in ("a b", "x" * 129, 'a"}'):
        r = client.get("/me", headers={"X-Request-ID": bad})
        assert uuid.UUID(r.headers["x-request-id"])


def test_a_draining_instance_is_not_ready_but_still_answers(client, monkeypatch, tmp_path):
    monkeypatch.setattr("ticketguard_common.app.DRAINING", tmp_path / "draining")
    assert client.get("/health/ready").status_code == 200
    (tmp_path / "draining").touch()
    assert_problem(client.get("/health/ready"), 503, "service_unavailable")
    assert client.get("/health/live").status_code == 200 and client.get("/me", headers=bearer(token())).status_code == 200


def test_health_y_metricas(client):
    assert client.get("/health/ready").status_code == 200
    client.probe["ok"] = False
    assert_problem(client.get("/health/ready"), 503, "service_unavailable")
    assert client.get("/health/live").status_code == 200
    client.get("/me")
    text = client.get("/metrics").text
    assert 'route="/me"' in text and "http_request_duration_seconds_bucket" in text


def test_log_json_sin_user_id():
    record = logging.makeLogRecord(
        {"msg": "hola", "levelname": "INFO", "user_hash": user_hash(UID)})
    line = JsonFormatter("s").format(record)
    assert json.loads(line)["user_hash"] == user_hash(UID) and UID not in line
