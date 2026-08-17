from __future__ import annotations

import copy
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from node_agent.descriptors import InboundDescriptor

NODE_ID = "00000000-0000-4000-8000-000000000010"
USER_ID = "00000000-0000-4000-8000-000000000001"


def make_command(
    command_type: str = "user.upsert",
    *,
    command_id: str | None = None,
    generation: int = 1,
    base_revision: int = 0,
    desired_revision: int = 1,
    targets: list[str] | None = None,
) -> dict:
    payload = {
        "command_id": command_id or str(uuid.uuid4()),
        "command_type": command_type,
        "issued_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "deadline": (datetime.now(UTC) + timedelta(minutes=5))
        .isoformat()
        .replace("+00:00", "Z"),
        "base_revision": base_revision,
        "desired_revision": desired_revision,
    }
    if command_type == "user.upsert":
        payload["user"] = {
            "user_id": USER_ID,
            "user_generation": generation,
            "enabled": True,
        }
    else:
        payload["user_id"] = USER_ID
        payload["user_generation"] = generation
    if targets:
        payload["target_inbound_instance_ids"] = targets
    return {
        "schema_version": "1.0",
        "api_version": "1.0",
        "type": "command",
        "message_id": str(uuid.uuid4()),
        "correlation_id": str(uuid.uuid4()),
        "node_id": NODE_ID,
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "payload": payload,
    }


@pytest.fixture
def command_factory():
    return make_command


@pytest.fixture
def descriptors(tmp_path: Path) -> list[InboundDescriptor]:
    token = tmp_path / "token"
    token.write_text("synthetic-token", encoding="utf-8")
    token.chmod(0o600)
    return [
        InboundDescriptor(
            descriptor_version="1.0",
            instance_id=instance_id,
            inbound_type="xray-vless",
            profile=profile,
            adapter="legacy_vpn_agent_v0",
            config_schema=f"balagan://schemas/inbounds/{profile}/1.0.0",
            capabilities=(
                "user.create",
                "user.get",
                "user.enable",
                "user.disable",
                "user.delete",
                "client_config.get",
            ),
            base_url=f"http://127.0.0.1:{port}",
            token_file=token,
        )
        for instance_id, profile, port in (
            ("test-xhttp-direct", "xhttp-direct", 9101),
            ("test-xhttp-cdn", "xhttp-cdn", 9102),
            ("test-grpc", "grpc", 9103),
        )
    ]


@pytest.fixture
def copied_command(command_factory):
    return lambda **kwargs: copy.deepcopy(command_factory(**kwargs))
