import importlib.util
import json
from pathlib import Path

import pytest

from ticketguard_common.messaging.broker import EXCHANGE, RETRY_DELAYS_SEC, dlq, retry_queue

DEFS = json.loads(Path("/topology/definitions.json").read_text())
QUEUES = {q["name"]: q for q in DEFS["queues"]}


def load(service):
    spec = importlib.util.spec_from_file_location(service, f"/services/{service}/app/topology.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_exchange_y_sin_credenciales():
    assert [(e["name"], e["type"], e["durable"]) for e in DEFS["exchanges"]] == [(EXCHANGE, "topic", True)]
    assert "users" not in DEFS


@pytest.mark.parametrize("service", ["queue-service", "reservation-service", "catalog-service",
                                     "profile-service", "payment-service"])
def test_definitions_coincide_con_el_servicio(service):
    topology = load(service)
    bound = [b["routing_key"] for b in DEFS["bindings"] if b["destination"] == topology.QUEUE]
    assert sorted(bound) == sorted(topology.TYPES)
    assert QUEUES[topology.QUEUE]["durable"] and QUEUES[dlq(topology.QUEUE)]["durable"]
    for delay in RETRY_DELAYS_SEC:
        assert QUEUES[retry_queue(topology.QUEUE, delay)]["arguments"] == {
            "x-message-ttl": delay * 1000, "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": topology.QUEUE}


def test_toda_clave_enlazada_tiene_contrato():
    for binding in DEFS["bindings"]:
        assert Path(f"/contracts/events/{binding['routing_key']}.v1.schema.json").exists()
