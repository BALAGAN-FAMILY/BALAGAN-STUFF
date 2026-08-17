from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy.orm import Session, sessionmaker

from control_plane.crypto import ConfigCipher
from control_plane.services import CoreService

TEST_FERNET_KEY = base64.urlsafe_b64encode(b"\x01" * 32).decode()
REPO = Path(__file__).resolve().parents[3]
CONTROL_SCHEMA = REPO / "contracts/control/v1/control-message.schema.json"


def capability_payload(*instance_ids: str) -> dict:
    instances = [
        {
            "instance_id": instance_id,
            "inbound_type": "xray-vless",
            "profile": "synthetic",
            "adapter": "legacy_vpn_agent_v0",
            "status": "ready",
            "operations": [
                "user.create",
                "user.enable",
                "user.disable",
                "user.delete",
                "client_config.get",
            ],
        }
        for instance_id in instance_ids
    ]
    digest = hashlib.sha256(repr(instances).encode()).hexdigest()
    return {
        "sequence": 1,
        "capability_hash": f"sha256:{digest}",
        "inbound_instances": instances,
    }


def validate_control_message(message: dict) -> None:
    schema = json.loads(CONTROL_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(message)


def seeded_service(
    session_factory: sessionmaker[Session], *instance_ids: str
) -> tuple[CoreService, str, Session]:
    session = session_factory()
    service = CoreService(
        session,
        public_url="https://core.example",
        config_cipher=ConfigCipher(TEST_FERNET_KEY),
    )
    node = service.register_node("test-node")
    service.update_capabilities(node.id, capability_payload(*instance_ids))
    return service, node.id, session
