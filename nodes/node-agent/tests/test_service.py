from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from node_agent.adapters import AdapterError, AdapterResult
from node_agent.journal import CommandJournal
from node_agent.service import NodeAgentService

REPO = Path(__file__).resolve().parents[3]
NODE_ID = "10"


class FakeAdapter:
    def __init__(self, instance_id: str, behavior: str = "success") -> None:
        self.instance_id = instance_id
        self.behavior = behavior
        self.calls: list[tuple[str, str]] = []
        self.traffic_uuid = "unknown-client"

    async def health(self) -> dict:
        if self.behavior == "health-failure":
            raise AdapterError("DEPENDENCY_UNAVAILABLE", "offline", retryable=True)
        return {"status": "ok"}

    async def info(self) -> dict:
        return {"agent_version": "0.1.0"}

    async def traffic(self) -> list[dict]:
        if self.behavior == "health-failure":
            raise AdapterError("DEPENDENCY_UNAVAILABLE", "offline", retryable=True)
        return [
            {
                "uuid": self.traffic_uuid,
                "upload_bytes": 12,
                "download_bytes": 34,
            }
        ]

    async def execute(self, command_type: str, user_id: str) -> AdapterResult:
        self.calls.append((command_type, user_id))
        if self.behavior == "retryable":
            raise AdapterError("DEPENDENCY_UNAVAILABLE", "offline", retryable=True)
        if self.behavior == "permanent":
            raise AdapterError("VALIDATION_FAILED", "bad", retryable=False)
        return AdapterResult("applied", f"vless://{user_id}@{self.instance_id}.example")


def _service(tmp_path: Path, descriptors, behaviors: dict[str, str] | None = None):
    adapters: dict[str, FakeAdapter] = {}
    behaviors = behaviors or {}

    def factory(descriptor):
        adapter = FakeAdapter(
            descriptor.instance_id, behaviors.get(descriptor.instance_id, "success")
        )
        adapters[descriptor.instance_id] = adapter
        return adapter

    journal = CommandJournal(tmp_path / "journal.sqlite3")
    return NodeAgentService(NODE_ID, journal, descriptors, factory), journal, adapters


@pytest.mark.asyncio
async def test_node_probe_is_durable_read_only_and_does_not_allocate_clients(
    tmp_path, descriptors, command_factory
):
    service, journal, adapters = _service(tmp_path, descriptors)
    capability = await service.capability_report()
    assert "node.probe.v1" in capability["payload"]["node_capabilities"]
    message = command_factory()
    payload = message["payload"]
    payload.clear()
    from datetime import UTC, datetime, timedelta

    payload.update(
        command_id=100,
        command_type="node.probe",
        desired_revision=1,
        deadline=(datetime.now(UTC) + timedelta(minutes=3)).isoformat(),
        nonce="a" * 64,
    )
    accepted = service.accept_command(message)
    assert not accepted.rejected
    result = await service.execute_command(message, accepted.acceptance)
    assert result["payload"]["probe"]["nonce"] == "a" * 64
    assert (
        result["payload"]["probe"]["capability_hash"]
        == capability["payload"]["capability_hash"]
    )
    assert result["payload"]["client_configs"] == []
    assert all(not adapter.calls for adapter in adapters.values())
    assert journal.user_ids_by_client_uuid() == {}
    assert journal.applied_revision() == 0
    journal.close()
    reopened = CommandJournal(tmp_path / "journal.sqlite3")
    service = NodeAgentService(NODE_ID, reopened, descriptors)
    replay = service.accept_command(message)
    assert replay.acceptance.duplicate
    assert await service.execute_command(message, replay.acceptance) == result
    message["payload"]["nonce"] = "b" * 64
    assert service.accept_command(message).rejected
    reopened.close()


@pytest.mark.asyncio
async def test_successful_command_applies_all_inbounds_and_replay_uses_cache(
    tmp_path: Path, descriptors, command_factory
) -> None:
    service, journal, adapters = _service(tmp_path, descriptors)
    command = command_factory()
    accepted = service.accept_command(command)
    assert accepted.ack["payload"]["status"] == "accepted"
    assert accepted.ack["payload"]["duplicate"] is False
    result = await service.execute_command(command, accepted.acceptance)
    assert result["payload"]["status"] == "succeeded"
    assert result["payload"]["applied_revision"] == 1
    assert len(result["payload"]["effects"]) == 3
    assert len(result["payload"]["client_configs"]) == 3
    adapter_user_ids = {
        user_id
        for adapter in adapters.values()
        for _command_type, user_id in adapter.calls
    }
    assert len(adapter_user_ids) == 1
    assert str(uuid.UUID(adapter_user_ids.pop())) != str(
        command["payload"]["user"]["user_id"]
    )

    replay = service.accept_command(command)
    replay_result = await service.execute_command(command, replay.acceptance)
    assert replay.ack["payload"]["duplicate"] is True
    assert replay_result == result
    assert sum(len(adapter.calls) for adapter in adapters.values()) == 3
    journal.close()


@pytest.mark.asyncio
async def test_partial_transient_failure_keeps_successful_configs(
    tmp_path: Path, descriptors, command_factory
) -> None:
    failing = descriptors[1].instance_id
    service, journal, _adapters = _service(
        tmp_path, descriptors, {failing: "retryable"}
    )
    command = command_factory()
    accepted = service.accept_command(command)
    result = await service.execute_command(command, accepted.acceptance)
    assert result["payload"]["status"] == "retrying"
    assert result["payload"]["applied_revision"] is None
    assert len(result["payload"]["client_configs"]) == 2
    effects = {
        item["inbound_instance_id"]: item for item in result["payload"]["effects"]
    }
    assert effects[failing]["status"] == "retrying"
    assert effects[failing]["error"]["retryable"] is True
    journal.close()


@pytest.mark.asyncio
async def test_generation_and_revision_conflicts_are_rejected(
    tmp_path: Path, descriptors, command_factory
) -> None:
    service, journal, _adapters = _service(tmp_path, descriptors)
    wrong_base = command_factory(base_revision=9)
    rejected = service.accept_command(wrong_base)
    assert rejected.rejected is True
    assert rejected.ack["payload"]["error"]["code"] == "REVISION_CONFLICT"

    delete = command_factory("user.delete")
    accepted = service.accept_command(delete)
    await service.execute_command(delete, accepted.acceptance)
    stale = service.accept_command(
        command_factory(
            "user.enable", generation=1, base_revision=1, desired_revision=2
        )
    )
    assert stale.rejected is True
    assert stale.ack["payload"]["error"]["code"] == "STALE_USER_GENERATION"
    journal.close()


def test_expired_command_is_rejected_without_journal_side_effect(
    tmp_path: Path, descriptors, command_factory
) -> None:
    service, journal, _adapters = _service(tmp_path, descriptors)
    command = command_factory()
    command["payload"]["deadline"] = "2000-01-01T00:00:00Z"
    rejected = service.accept_command(command)
    assert rejected.rejected is True
    assert rejected.ack["payload"]["error"]["code"] == "COMMAND_EXPIRED"
    assert journal.get(command["payload"]["command_id"]) is None
    journal.close()


@pytest.mark.asyncio
async def test_capability_hash_sequence_is_stable_and_health_is_summarized(
    tmp_path: Path, descriptors
) -> None:
    degraded = descriptors[2].instance_id
    service, journal, _adapters = _service(
        tmp_path, descriptors, {degraded: "health-failure"}
    )
    first = await service.capability_report()
    second = await service.capability_report()
    assert first["payload"]["capability_hash"] == second["payload"]["capability_hash"]
    assert first["payload"]["sequence"] == second["payload"]["sequence"] == 1
    assert first["payload"]["summary"] == {
        "ready": 2,
        "degraded": 1,
        "incompatible": 0,
    }
    heartbeat = service.heartbeat(first["payload"]["summary"])
    assert heartbeat["payload"]["status"] == "degraded"
    journal.close()


@pytest.mark.asyncio
async def test_emitted_messages_match_control_schema(
    tmp_path: Path, descriptors, command_factory
) -> None:
    schema = json.loads(
        (REPO / "contracts/control/v1/control-message.schema.json").read_text(
            encoding="utf-8"
        )
    )
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    service, journal, _adapters = _service(tmp_path, descriptors)
    capability = await service.capability_report()
    command = command_factory()
    accepted = service.accept_command(command)
    result = await service.execute_command(command, accepted.acceptance)
    for message in (
        service.hello(),
        capability,
        service.heartbeat(capability["payload"]["summary"]),
        service.version_report(),
        await service.traffic_report(),
        accepted.ack,
        result,
    ):
        validator.validate(message)
    journal.close()


@pytest.mark.asyncio
async def test_traffic_report_is_absolute_and_marks_unavailable_inbounds(
    tmp_path: Path, descriptors, command_factory
) -> None:
    unavailable = descriptors[1].instance_id
    service, journal, adapters = _service(
        tmp_path, descriptors, {unavailable: "health-failure"}
    )
    command = command_factory()
    accepted = service.accept_command(command)
    client_uuid = journal.client_uuid(str(command["payload"]["user"]["user_id"]))
    for adapter in adapters.values():
        adapter.traffic_uuid = client_uuid

    report = await service.traffic_report()

    assert report["type"] == "traffic_report"
    assert report["payload"]["sequence"] == 1
    assert report["payload"]["unavailable_inbound_instance_ids"] == [unavailable]
    assert {item["inbound_instance_id"] for item in report["payload"]["samples"]} == {
        descriptors[0].instance_id,
        descriptors[2].instance_id,
    }
    assert {item["user_id"] for item in report["payload"]["samples"]} == {
        command["payload"]["user"]["user_id"]
    }
    assert accepted.acceptance is not None
    journal.close()


@pytest.mark.asyncio
async def test_traffic_report_ignores_unknown_xray_client_uuid(
    tmp_path: Path, descriptors
) -> None:
    service, journal, _adapters = _service(tmp_path, descriptors)

    report = await service.traffic_report()

    assert report["payload"]["samples"] == []
    journal.close()
