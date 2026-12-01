from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from .adapters import AdapterError, AdapterResult, LegacyVpnAgentV0
from .descriptors import InboundDescriptor
from .journal import (
    CommandAcceptance,
    CommandJournal,
    JournalError,
    ReplayConflict,
    StaleGeneration,
)
from .messages import envelope, timestamp

SUPPORTED_COMMANDS = frozenset(
    {
        "user.upsert",
        "user.disable",
        "user.enable",
        "user.delete",
        "client_configs.get",
        "node.probe",
        "subscription.upsert",
        "subscription.delete",
    }
)


class Adapter(Protocol):
    async def health(self) -> dict[str, Any]: ...

    async def info(self) -> dict[str, Any]: ...

    async def traffic(self) -> list[dict[str, Any]]: ...

    async def execute(self, command_type: str, user_id: str) -> AdapterResult: ...


@dataclass(frozen=True, slots=True)
class AcceptedCommand:
    acceptance: CommandAcceptance | None
    ack: dict[str, Any]
    rejected: bool = False


class NodeAgentService:
    def __init__(
        self,
        node_id: str,
        journal: CommandJournal,
        descriptors: list[InboundDescriptor],
        adapter_factory: Callable[[InboundDescriptor], Adapter] = LegacyVpnAgentV0,
        node_agent_version: str = "0.1.0",
    ) -> None:
        self.node_id = node_id
        self.journal = journal
        self.adapter_factory = adapter_factory
        self.descriptors = {
            descriptor.instance_id: descriptor for descriptor in descriptors
        }
        self.adapters = {
            instance_id: adapter_factory(descriptor)
            for instance_id, descriptor in self.descriptors.items()
        }
        self.node_agent_version = node_agent_version
        self._capability_hash = ""
        self._execution_lock = asyncio.Lock()
        self.journal.initialize_revision_fences(sorted(self.descriptors))

    def accept_command(self, message: Mapping[str, Any]) -> AcceptedCommand:
        payload = message.get("payload")
        correlation_id = str(message.get("correlation_id") or message.get("message_id"))
        if not isinstance(payload, Mapping):
            return self._rejected_ack(
                "", correlation_id, "VALIDATION_FAILED", "payload must be an object"
            )
        command_id = str(payload.get("command_id", ""))
        command_type = payload.get("command_type")
        if command_type not in SUPPORTED_COMMANDS:
            return self._rejected_ack(
                command_id,
                correlation_id,
                "UNSUPPORTED_CAPABILITY",
                f"unsupported command type: {command_type}",
            )
        if command_type == "node.probe":
            nonce = payload.get("nonce")
            if (
                not isinstance(nonce, str)
                or len(nonce) != 64
                or any(c not in "0123456789abcdef" for c in nonce)
            ):
                return self._rejected_ack(
                    command_id,
                    correlation_id,
                    "VALIDATION_FAILED",
                    "invalid probe nonce",
                )
        existing = self.journal.get(command_id)
        deadline = payload.get("deadline")
        try:
            deadline_at = datetime.fromisoformat(str(deadline))
        except ValueError:
            return self._rejected_ack(
                command_id,
                correlation_id,
                "VALIDATION_FAILED",
                "deadline must be RFC 3339",
            )
        if deadline_at.tzinfo is None:
            return self._rejected_ack(
                command_id,
                correlation_id,
                "VALIDATION_FAILED",
                "deadline must include a UTC offset",
            )
        if existing is None and deadline_at <= datetime.now(UTC):
            return self._rejected_ack(
                command_id,
                correlation_id,
                "COMMAND_EXPIRED",
                "command deadline has elapsed",
            )

        base_revision = payload.get("base_revision")
        if (
            existing is None
            and base_revision is not None
            and base_revision != self.journal.applied_revision()
        ):
            return self._rejected_ack(
                command_id,
                correlation_id,
                "REVISION_CONFLICT",
                f"base_revision {base_revision} does not match applied_revision {self.journal.applied_revision()}",
            )
        try:
            acceptance = self.journal.accept(
                message, default_targets=sorted(self.descriptors)
            )
        except ReplayConflict as exc:
            return self._rejected_ack(
                command_id, correlation_id, "COMMAND_REPLAY_CONFLICT", str(exc)
            )
        except StaleGeneration as exc:
            return self._rejected_ack(
                command_id, correlation_id, "STALE_USER_GENERATION", str(exc)
            )
        except JournalError as exc:
            return self._rejected_ack(
                command_id, correlation_id, "VALIDATION_FAILED", str(exc)
            )

        ack = envelope(
            node_id=self.node_id,
            message_type="command_ack",
            correlation_id=correlation_id,
            payload={
                "command_id": _wire_command_id(acceptance.command_id),
                "status": "accepted",
                "accepted_at": timestamp(),
                "duplicate": acceptance.duplicate,
                "error": None,
            },
        )
        return AcceptedCommand(acceptance, ack)

    async def execute_command(
        self, message: Mapping[str, Any], acceptance: CommandAcceptance
    ) -> dict[str, Any]:
        async with self._execution_lock:
            return await self._execute_command(message, acceptance)

    async def _execute_command(
        self, message: Mapping[str, Any], acceptance: CommandAcceptance
    ) -> dict[str, Any]:
        if acceptance.result is not None and acceptance.status in {
            "succeeded",
            "failed",
            "expired",
        }:
            return acceptance.result

        payload = message["payload"]
        command_id = str(payload["command_id"])
        command_type = payload["command_type"]
        if command_type == "node.probe":
            self.journal.mark_running(command_id)
            result = envelope(
                node_id=self.node_id,
                message_type="command_result",
                correlation_id=str(
                    message.get("correlation_id") or message.get("message_id")
                ),
                payload={
                    "command_id": _wire_command_id(command_id),
                    "status": "succeeded",
                    "desired_revision": payload["desired_revision"],
                    "applied_revision": None,
                    "started_at": timestamp(),
                    "finished_at": timestamp(),
                    "effects": [],
                    "client_configs": [],
                    "error": None,
                    "probe": {
                        "nonce": payload["nonce"],
                        "capability_hash": self._capability_hash,
                        "inbound_instance_ids": sorted(self.descriptors),
                    },
                },
            )
            self.journal.mark_result(command_id, result)
            return result
        if command_type in {"subscription.upsert", "subscription.delete"}:
            return self._execute_subscription(message, command_id)
        user = payload.get("user") if command_type == "user.upsert" else payload
        user_id = user["user_id"]
        client_uuid = self.journal.client_uuid(str(user_id))
        targets = payload.get("target_inbound_instance_ids") or sorted(self.descriptors)
        self.journal.mark_running(command_id)
        started_at = timestamp()

        effects: list[dict[str, Any]] = []
        client_configs: list[dict[str, Any]] = []
        has_retryable = False
        has_permanent = False
        for instance_id in targets:
            if self.journal.target_superseded(payload, instance_id):
                effects.append(
                    {
                        "inbound_instance_id": instance_id,
                        "status": "noop",
                        "superseded": True,
                        "error": None,
                    }
                )
                continue
            adapter = self.adapters.get(instance_id)
            if adapter is None:
                has_permanent = True
                effects.append(
                    {
                        "inbound_instance_id": instance_id,
                        "status": "failed",
                        "error": {
                            "code": "UNSUPPORTED_CAPABILITY",
                            "message": "unknown inbound instance",
                            "retryable": False,
                            "details": {},
                            "causes": [],
                        },
                    }
                )
                continue
            try:
                adapter_result = await adapter.execute(command_type, client_uuid)
                effects.append(
                    {
                        "inbound_instance_id": instance_id,
                        "status": adapter_result.effect,
                        "error": None,
                    }
                )
                if adapter_result.client_config:
                    content = adapter_result.client_config
                    client_configs.append(
                        {
                            "inbound_instance_id": instance_id,
                            "config_type": "uri",
                            "media_type": "text/uri-list",
                            "content": content,
                            "content_hash": f"sha256:{hashlib.sha256(content.encode()).hexdigest()}",
                        }
                    )
            except AdapterError as exc:
                has_retryable = has_retryable or exc.retryable
                has_permanent = has_permanent or not exc.retryable
                effects.append(
                    {
                        "inbound_instance_id": instance_id,
                        "status": "retrying" if exc.retryable else "failed",
                        "error": exc.as_dict(),
                    }
                )

        if has_retryable:
            status = "retrying"
        elif has_permanent:
            status = "failed"
        else:
            status = "succeeded"
        desired_revision = payload["desired_revision"]
        applied_revision = (
            desired_revision
            if status == "succeeded" and not any(e.get("superseded") for e in effects)
            else None
        )
        result_error = None
        if status != "succeeded":
            result_error = {
                "code": "PARTIAL_TARGET_FAILURE",
                "message": "one or more inbound targets were not applied",
                "retryable": status == "retrying",
                "details": {},
                "causes": [],
            }
        result = envelope(
            node_id=self.node_id,
            message_type="command_result",
            correlation_id=str(
                message.get("correlation_id") or message.get("message_id")
            ),
            payload={
                "command_id": _wire_command_id(command_id),
                "status": status,
                "desired_revision": desired_revision,
                "applied_revision": applied_revision,
                "started_at": started_at,
                "finished_at": timestamp(),
                "effects": effects,
                "client_configs": client_configs,
                "error": result_error,
            },
        )
        self.journal.mark_result(command_id, result)
        if applied_revision is not None:
            self.journal.set_applied_revision(applied_revision)
        return result

    def _execute_subscription(
        self, message: Mapping[str, Any], command_id: str
    ) -> dict[str, Any]:
        payload = message["payload"]
        self.journal.mark_running(command_id)
        started_at = timestamp()
        try:
            self.journal.apply_subscription(payload)
            status = "succeeded"
            error = None
        except JournalError as exc:
            status = "failed"
            error = {
                "code": "VALIDATION_FAILED",
                "message": str(exc),
                "retryable": False,
                "details": {},
                "causes": [],
            }
        revision = payload["desired_revision"]
        result = envelope(
            node_id=self.node_id,
            message_type="command_result",
            correlation_id=str(
                message.get("correlation_id") or message.get("message_id")
            ),
            payload={
                "command_id": _wire_command_id(command_id),
                "status": status,
                "desired_revision": revision,
                "applied_revision": revision if status == "succeeded" else None,
                "started_at": started_at,
                "finished_at": timestamp(),
                "effects": [],
                "client_configs": [],
                "error": error,
            },
        )
        self.journal.mark_result(command_id, result)
        if status == "succeeded":
            self.journal.set_applied_revision(revision)
        return result

    async def refresh_descriptors(self, descriptors: list[InboundDescriptor]) -> bool:
        incoming = {descriptor.instance_id: descriptor for descriptor in descriptors}
        if incoming == self.descriptors:
            return False
        old_adapters = self.adapters
        new_adapters: dict[str, Adapter] = {}
        for instance_id, descriptor in incoming.items():
            if self.descriptors.get(instance_id) == descriptor:
                new_adapters[instance_id] = old_adapters[instance_id]
            else:
                new_adapters[instance_id] = self.adapter_factory(descriptor)
        for instance_id, adapter in old_adapters.items():
            if (
                instance_id not in new_adapters
                or new_adapters[instance_id] is not adapter
            ):
                close = getattr(adapter, "close", None)
                if close is not None:
                    await close()
        self.descriptors = incoming
        self.adapters = new_adapters
        return True

    async def capability_report(self) -> dict[str, Any]:
        instances: list[dict[str, Any]] = []
        ready = degraded = incompatible = 0
        for instance_id in sorted(self.descriptors):
            descriptor = self.descriptors[instance_id]
            status = "ready"
            info: dict[str, Any] = {}
            try:
                await self.adapters[instance_id].health()
                info = await self.adapters[instance_id].info()
                ready += 1
            except AdapterError:
                status = "degraded"
                degraded += 1
            instances.append(
                {
                    "instance_id": instance_id,
                    "name": descriptor.name or instance_id,
                    "inbound_type": descriptor.inbound_type,
                    "profile": descriptor.profile,
                    "adapter": descriptor.adapter,
                    "status": status,
                    "agent_version": str(info.get("agent_version", "0.1.0")),
                    "operations": list(descriptor.capabilities),
                    "config_schema": descriptor.config_schema,
                }
            )
        canonical = json.dumps(instances, sort_keys=True, separators=(",", ":"))
        capability_hash = f"sha256:{hashlib.sha256(canonical.encode()).hexdigest()}"
        sequence = int(self.journal.get_metadata("capability_sequence", "0"))
        if capability_hash != self.journal.get_metadata("capability_hash", ""):
            sequence += 1
            self.journal.set_metadata("capability_sequence", str(sequence))
            self.journal.set_metadata("capability_hash", capability_hash)
        self._capability_hash = capability_hash
        return envelope(
            node_id=self.node_id,
            message_type="capability_report",
            correlation_id=f"capabilities-{sequence}",
            payload={
                "sequence": sequence,
                "capability_hash": capability_hash,
                "node_capabilities": [
                    "commands.v1",
                    "node.probe.v1",
                    "desired_state.full",
                    "traffic.absolute.v1",
                ],
                "inbound_instances": instances,
                "summary": {
                    "ready": ready,
                    "degraded": degraded,
                    "incompatible": incompatible,
                },
                "subscription_replica_manifest": self.journal.subscription_manifest(),
            },
        )

    def hello(self) -> dict[str, Any]:
        message = envelope(
            node_id=self.node_id,
            message_type="hello",
            correlation_id=f"hello-{self.node_id}",
            payload={
                "node_agent_version": self.node_agent_version,
                "supported_api_versions": ["1.0"],
                "preferred_api_version": "1.0",
                "features": [
                    "commands.v1",
                    "node.probe.v1",
                    "desired_state.full",
                    "traffic.absolute.v1",
                    "result_ack.v1",
                ],
                "last_applied_revision": self.journal.applied_revision(),
                "last_capability_sequence": int(
                    self.journal.get_metadata("capability_sequence", "0")
                ),
            },
        )
        last_core_message_id = self.journal.get_metadata("last_core_message_id", "")
        if last_core_message_id:
            message["payload"]["last_core_message_id"] = last_core_message_id
        return message

    def heartbeat(self, summary: Mapping[str, int]) -> dict[str, Any]:
        sequence = int(self.journal.get_metadata("heartbeat_sequence", "0")) + 1
        self.journal.set_metadata("heartbeat_sequence", str(sequence))
        degraded = summary.get("degraded", 0)
        incompatible = summary.get("incompatible", 0)
        return envelope(
            node_id=self.node_id,
            message_type="heartbeat",
            payload={
                "sequence": sequence,
                "status": "degraded" if degraded or incompatible else "online",
                "desired_revision": self.journal.applied_revision(),
                "applied_revision": self.journal.applied_revision(),
                "inbound_summary": {
                    "ready": summary.get("ready", 0),
                    "degraded": degraded,
                    "incompatible": incompatible,
                },
                "command_queue_depth": 0,
                "subscription_replica_manifest": self.journal.subscription_manifest(),
            },
        )

    async def traffic_report(self) -> dict[str, Any]:
        counter_epoch = self.journal.get_metadata("traffic_epoch", "")
        if not counter_epoch:
            counter_epoch = str(uuid.uuid4())
            self.journal.set_metadata("traffic_epoch", counter_epoch)
        sequence = int(self.journal.get_metadata("traffic_sequence", "0")) + 1
        self.journal.set_metadata("traffic_sequence", str(sequence))
        samples: list[dict[str, Any]] = []
        unavailable: list[str] = []
        user_ids_by_client_uuid = self.journal.user_ids_by_client_uuid()
        for instance_id in sorted(self.adapters):
            try:
                raw_samples = await self.adapters[instance_id].traffic()
            except AdapterError:
                unavailable.append(instance_id)
                continue
            for raw in raw_samples:
                client_uuid = raw.get("uuid")
                user_id = user_ids_by_client_uuid.get(str(client_uuid))
                upload = raw.get("upload_bytes")
                download = raw.get("download_bytes")
                if (
                    user_id is None
                    or not user_id.isdigit()
                    or int(user_id) < 1
                    or not isinstance(upload, int)
                    or isinstance(upload, bool)
                    or upload < 0
                    or not isinstance(download, int)
                    or isinstance(download, bool)
                    or download < 0
                ):
                    continue
                samples.append(
                    {
                        "inbound_instance_id": instance_id,
                        "user_id": int(user_id),
                        "upload_bytes": upload,
                        "download_bytes": download,
                    }
                )
        return envelope(
            node_id=self.node_id,
            message_type="traffic_report",
            correlation_id=f"traffic-{sequence}",
            payload={
                "sequence": sequence,
                "counter_epoch": counter_epoch,
                "samples": samples,
                "unavailable_inbound_instance_ids": unavailable,
            },
        )

    def version_report(self) -> dict[str, Any]:
        components = [
            {
                "component": "node-agent",
                "version": self.node_agent_version,
                "api_min": "1.0",
                "api_max": "1.0",
            }
        ]
        for descriptor in sorted(
            self.descriptors.values(), key=lambda item: item.instance_id
        ):
            components.append(
                {
                    "component": "inbound-agent",
                    "instance_id": descriptor.instance_id,
                    "version": "0.1.0",
                    "adapter": descriptor.adapter,
                }
            )
        inventory_hash = hashlib.sha256(
            json.dumps(components, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return envelope(
            node_id=self.node_id,
            message_type="version_report",
            correlation_id=f"versions-{inventory_hash[:16]}",
            payload={
                "inventory_hash": f"sha256:{inventory_hash}",
                "components": components,
            },
        )

    def _rejected_ack(
        self, command_id: str, correlation_id: str, code: str, message: str
    ) -> AcceptedCommand:
        ack = envelope(
            node_id=self.node_id,
            message_type="command_ack",
            correlation_id=correlation_id,
            payload={
                "command_id": _wire_command_id(command_id),
                "status": "rejected",
                "accepted_at": timestamp(),
                "duplicate": False,
                "error": {
                    "code": code,
                    "message": message,
                    "retryable": False,
                    "details": {},
                    "causes": [],
                },
            },
        )
        return AcceptedCommand(None, ack, rejected=True)


def _wire_command_id(command_id: str) -> int:
    return int(command_id) if command_id.isdigit() and int(command_id) > 0 else 1
