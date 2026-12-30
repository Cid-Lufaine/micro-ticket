"""Client of payment-service: what counts as "no answer"."""
import uuid

import httpx
import pytest
from app.payments import PaymentClient
from app.settings import Settings
from conftest import METHOD


def client(handler):
    c = PaymentClient(Settings(database_url="postgresql+psycopg://x", rabbitmq_url="amqp://x",
                               service_token_secret="x" * 32, payment_retry_delays_sec=(0, 0)))
    c._http = httpx.AsyncClient(base_url="http://payment", transport=httpx.MockTransport(handler))
    return c


async def test_instance_killed_while_connecting_is_retried_with_the_same_key():
    keys, order = [], uuid.uuid4()

    def handler(request):
        keys.append(request.headers["Idempotency-Key"])
        if len(keys) == 1:
            None.getpeername()  # what anyio does with a socket already dropped
        return httpx.Response(201, json={"id": str(uuid.uuid4()), "status": "SUCCEEDED", "failure_code": None})

    c = client(handler)
    payment = await c.charge(order, 100, METHOD)
    await c.close()
    assert payment.status == "SUCCEEDED"
    assert keys == [str(order)] * 2


async def test_another_attribute_error_is_not_hidden():
    def handler(request):
        None.other()

    c = client(handler)
    with pytest.raises(AttributeError):
        await c.charge(uuid.uuid4(), 100, METHOD)
    await c.close()
