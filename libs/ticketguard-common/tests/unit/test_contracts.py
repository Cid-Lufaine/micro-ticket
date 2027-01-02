import json
import re
import uuid
from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import validate
from referencing import Registry, Resource

import ticketguard_common
from ticketguard_common.errors import _HTTP_CODES
from ticketguard_common.messaging.envelope import Envelope

CONTRACTS = Path("/contracts")
SCHEMAS = {p.name: json.loads(p.read_text(encoding="utf-8"))
           for p in (CONTRACTS / "events").glob("*.json")}
REGISTRY = Registry().with_resources(
    (s["$id"], Resource.from_contents(s)) for s in SCHEMAS.values())
MESSAGES = sorted(n for n in SCHEMAS if not n.startswith("envelope"))


def validator(name):
    return Draft202012Validator(SCHEMAS[name], registry=REGISTRY, format_checker=FormatChecker())


def test_every_message_of_the_section():
    assert {n.removesuffix(".v1.schema.json") for n in MESSAGES} == {
        "event.published", "event.status_changed", "friendship.created", "friendship.removed",
        "admission.granted", "admission.ended", "hold.created", "hold.closed", "payment.completed",
        "availability.changed", "availability.snapshot", "ticket.issued", "user.registered",
        "event.prices_changed", "event.sold_out", "ticket.cancelled", "user.identity_changed"}


@pytest.mark.parametrize("name", MESSAGES)
def test_valid_schema_and_example(name):
    Draft202012Validator.check_schema(SCHEMAS[name])
    for example in SCHEMAS[name]["examples"]:
        validator(name).validate(example)


@pytest.mark.parametrize("name", MESSAGES)
def test_what_the_library_produces_meets_the_contract(name):
    ex = SCHEMAS[name]["examples"][0]
    envelope = Envelope(type=ex["type"], producer=ex["producer"], data=ex["data"])
    validator(name).validate(json.loads(envelope.model_dump_json()))


@pytest.mark.parametrize("name", MESSAGES)
def test_rejects_missing_fields_and_invalid_uuid(name):
    schema = SCHEMAS[name]
    for field in schema["properties"]["data"]["required"]:
        bad = deepcopy(schema["examples"][0])
        del bad["data"][field]
        assert not validator(name).is_valid(bad), field
    bad = deepcopy(schema["examples"][0])
    bad["event_id"] = "no-uuid"
    assert not validator(name).is_valid(bad)


@pytest.mark.parametrize("name", MESSAGES)
def test_additive_changes_allowed(name):
    ex = deepcopy(SCHEMAS[name]["examples"][0])
    ex["new"] = 1
    ex["data"]["new"] = 1
    validator(name).validate(ex)
    assert Envelope.model_validate(ex).event_id == uuid.UUID(ex["event_id"])


def test_valid_openapi_and_critical_posts_with_idempotency():
    spec = yaml.safe_load((CONTRACTS / "openapi/ticketguard-v1.yaml").read_text(encoding="utf-8"))
    validate(spec)
    assert spec["openapi"].startswith("3.1")
    for path in ("/v1/holds", "/v1/holds/{holdId}/checkout", "/internal/v1/payments"):
        refs = [p.get("$ref") for p in spec["paths"][path]["post"]["parameters"]]
        assert "#/components/parameters/IdempotencyKey" in refs
    ids = [op["operationId"] for item in spec["paths"].values()
           for method, op in item.items() if method in ("get", "post", "delete")]
    assert len(ids) == len(set(ids))


def test_every_error_code_in_use_is_in_the_openapi():
    spec = yaml.safe_load((CONTRACTS / "openapi/ticketguard-v1.yaml").read_text(encoding="utf-8"))
    documented = {c["const"] for c in spec["components"]["schemas"]["ErrorCode"]["oneOf"]}
    used = set(_HTTP_CODES.values())
    for root in (Path(ticketguard_common.__file__).parent, Path("/services")):
        for path in root.rglob("*.py"):
            used |= set(re.findall(r"ProblemError\(\s*\d{3},\s*\"(\w+)\"", path.read_text(encoding="utf-8")))
    assert {"missing_header", "account_not_verified", "insufficient_scope"} <= used
    assert used | {"attempts_exhausted", "http_error"} <= documented
