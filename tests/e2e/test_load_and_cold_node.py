from __future__ import annotations

import hashlib
import time

from control_plane.models import Command, User, UserAssignment
from control_plane.services import CoreService
from sqlalchemy import func, select


def _capabilities(prefix: str) -> dict:
    instances = [
        {
            "instance_id": f"{prefix}-{profile}",
            "inbound_type": "xray-vless",
            "profile": profile,
            "adapter": "legacy_vpn_agent_v0",
            "status": "ready",
            "operations": [
                "user.create",
                "user.enable",
                "user.disable",
                "user.delete",
            ],
        }
        for profile in ("xhttp-direct", "xhttp-cdn", "grpc")
    ]
    digest = hashlib.sha256(repr(instances).encode()).hexdigest()
    return {
        "sequence": 1,
        "capability_hash": f"sha256:{digest}",
        "inbound_instances": instances,
    }


def test_2000_users_and_cold_node_recovery(core_runtime) -> None:
    session_factory, cipher = core_runtime
    with session_factory() as session:
        core = CoreService(
            session, public_url="https://core.example", config_cipher=cipher
        )
        warm = core.register_node("warm-node")
        core.update_capabilities(warm.id, _capabilities("warm"))
        started = time.monotonic()
        for _ in range(2_000):
            core.create_user()
        users_elapsed = time.monotonic() - started

        cold = core.register_node("cold-node")
        core.update_capabilities(cold.id, _capabilities("cold"))
        total_elapsed = time.monotonic() - started

        assert session.scalar(select(func.count()).select_from(User)) == 2_000
        assert (
            session.scalar(select(func.count()).select_from(UserAssignment)) == 12_000
        )
        assert session.scalar(select(func.count()).select_from(Command)) == 8_000
        assert cold.desired_revision == 6_000
        assert users_elapsed < 120
        assert total_elapsed < 180
