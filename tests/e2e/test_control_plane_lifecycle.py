from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from control_plane.models import Command, utcnow
from control_plane.services import CoreService, InvalidTransition
from node_agent.adapters import AdapterError, AdapterResult
from node_agent.descriptors import InboundDescriptor
from node_agent.journal import CommandJournal
from node_agent.service import NodeAgentService
from sqlalchemy import select


class SyntheticInbound:
    def __init__(self, descriptor: InboundDescriptor, failures: set[str]) -> None:
        self.descriptor = descriptor
        self.failures = failures
        self.side_effects = 0

    async def health(self) -> dict:
        return {"status": "ok"}

    async def info(self) -> dict:
        return {"agent_version": "0.1.0"}

    async def execute(self, command_type: str, user_id: str) -> AdapterResult:
        self.side_effects += 1
        if self.descriptor.instance_id in self.failures:
            raise AdapterError(
                "SYNTHETIC_FAILURE", "inbound unavailable", retryable=True
            )
        effect = {
            "user.upsert": "applied",
            "user.disable": "disabled",
            "user.enable": "enabled",
            "user.delete": "deleted",
        }[command_type]
        config = None
        if command_type == "user.upsert":
            config = (
                f"vless://{user_id}@{self.descriptor.instance_id}.example:443"
                "?type=xhttp#synthetic"
            )
        return AdapterResult(effect, config)


def _descriptors() -> list[InboundDescriptor]:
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
                "user.enable",
                "user.disable",
                "user.delete",
                "client_config.get",
            ),
            base_url=f"http://127.0.0.1:{port}",
            token_file=Path("/synthetic/token"),
        )
        for instance_id, profile, port in (
            ("test-xhttp-direct", "xhttp-direct", 9101),
            ("test-xhttp-cdn", "xhttp-cdn", 9102),
            ("test-grpc", "grpc", 9103),
        )
    ]


def _command(session, user_id: str, command_type: str) -> Command:
    command = session.scalars(
        select(Command)
        .where(Command.user_id == user_id, Command.command_type == command_type)
        .order_by(Command.created_at.desc())
    ).first()
    assert command is not None
    return command


def _roundtrip(core: CoreService, node: NodeAgentService, command: Command) -> dict:
    accepted = node.accept_command(command.payload)
    assert not accepted.rejected and accepted.acceptance is not None
    core.accept_command_ack(node.node_id, accepted.ack["payload"])
    result = asyncio.run(node.execute_command(command.payload, accepted.acceptance))
    core.apply_command_result(node.node_id, result["payload"])
    return result


def test_full_lifecycle_restart_dedup_and_partial_recovery(
    core_runtime, tmp_path
) -> None:
    session_factory, cipher = core_runtime
    session = session_factory()
    core = CoreService(session, public_url="https://core.example", config_cipher=cipher)
    core_node = core.register_node("test-node")
    failures = {"test-grpc"}
    adapters: dict[str, SyntheticInbound] = {}

    def adapter_factory(descriptor: InboundDescriptor) -> SyntheticInbound:
        adapter = SyntheticInbound(descriptor, failures)
        adapters[descriptor.instance_id] = adapter
        return adapter

    journal_path = tmp_path / "node-agent.db"
    journal = CommandJournal(journal_path)
    node = NodeAgentService(
        core_node.id,
        journal,
        _descriptors(),
        adapter_factory=adapter_factory,
    )
    capability = asyncio.run(node.capability_report())
    core.update_capabilities(core_node.id, capability["payload"])

    user, token = core.create_user()
    upsert = _command(session, user.id, "user.upsert")
    partial = _roundtrip(core, node, upsert)
    assert partial["payload"]["status"] == "retrying"
    assert len(core.subscription_contents(token)[1]) == 2

    failures.clear()
    success = _roundtrip(core, node, upsert)
    assert success["payload"]["status"] == "succeeded"
    assert len(core.subscription_contents(token)[1]) == 3
    side_effect_count = sum(adapter.side_effects for adapter in adapters.values())
    duplicate = _roundtrip(core, node, upsert)
    assert duplicate == success
    assert (
        sum(adapter.side_effects for adapter in adapters.values()) == side_effect_count
    )

    journal.close()
    restarted_journal = CommandJournal(journal_path)
    restarted_node = NodeAgentService(
        core_node.id,
        restarted_journal,
        _descriptors(),
        adapter_factory=adapter_factory,
    )
    replay = restarted_node.accept_command(upsert.payload)
    assert replay.acceptance is not None and replay.acceptance.duplicate
    assert (
        asyncio.run(restarted_node.execute_command(upsert.payload, replay.acceptance))
        == success
    )

    session.close()
    restarted_session = session_factory()
    restarted_core = CoreService(
        restarted_session,
        public_url="https://core.example",
        config_cipher=cipher,
    )
    assert len(restarted_core.subscription_contents(token)[1]) == 3
    restarted_user = restarted_session.get(type(user), user.id)
    assert restarted_user is not None
    original_identity = (restarted_user.id, restarted_user.generation)

    restarted_core.suspend_user(user.id)
    _roundtrip(
        restarted_core,
        restarted_node,
        _command(restarted_session, user.id, "user.disable"),
    )
    assert len(restarted_core.subscription_contents(token)[1]) == 3
    restarted_core.enable_user(user.id)
    _roundtrip(
        restarted_core,
        restarted_node,
        _command(restarted_session, user.id, "user.enable"),
    )
    assert (restarted_user.id, restarted_user.generation) == original_identity

    restarted_core.suspend_user(user.id, now=utcnow() - timedelta(days=31))
    assert restarted_core.mark_due_users_deleting() == 1
    _roundtrip(
        restarted_core,
        restarted_node,
        _command(restarted_session, user.id, "user.delete"),
    )
    with pytest.raises(InvalidTransition, match="gone"):
        restarted_core.subscription_contents(token)
    restarted_journal.close()
