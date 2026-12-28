"""Utilidades de los stubs: identificadores deterministas, validación contra contratos y publicación."""
import hashlib
import json
import os
import uuid
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from ticketguard_common.messaging.broker import Publisher
from ticketguard_common.messaging.envelope import Envelope

CONTRACTS = Path("/contracts")
OUT = Path("/scripts/out")
BATCH = 500


def stable_id(name: str) -> str:
    """UUID v4 reproducible: el seed genera siempre los mismos usuarios y eventos."""
    digest = hashlib.sha256(f"ticketguard:{name}".encode()).digest()
    return str(uuid.UUID(bytes=digest[:16], version=4))


def iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@cache
def _validators() -> dict[str, Draft202012Validator]:
    schemas = [json.loads(p.read_text(encoding="utf-8"))
               for p in (CONTRACTS / "events").glob("*.json")]
    registry = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in schemas)
    return {s["title"]: Draft202012Validator(s, registry=registry, format_checker=FormatChecker())
            for s in schemas}


def message(kind: str, producer: str, data: dict) -> Envelope:
    """Construye el sobre y lo valida: un stub nunca publica algo fuera de contrato."""
    envelope = Envelope(type=kind, producer=producer, data=data)
    _validators()[kind].validate(json.loads(envelope.model_dump_json()))
    return envelope


async def publish(envelopes: list[Envelope]) -> None:
    publisher = Publisher(os.environ["RABBITMQ_URL"])
    try:
        for i in range(0, len(envelopes), BATCH):
            await publisher.publish(envelopes[i:i + BATCH])
    finally:
        await publisher.close()
