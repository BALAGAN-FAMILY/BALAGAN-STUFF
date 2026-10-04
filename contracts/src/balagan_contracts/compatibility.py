"""Small transport-neutral compatibility oracle used by contract consumers."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal


class ContractViolation(ValueError):
    """A message violates an invariant that must never be repaired implicitly."""


class UnsupportedMessageType(ContractViolation):
    """The envelope is understood but its message type has no registered action."""


KNOWN_MESSAGE_TYPES = frozenset(
    {
        "hello",
        "hello_ack",
        "heartbeat",
        "capability_report",
        "version_report",
        "traffic_report",
        "command",
        "command_ack",
        "command_result",
        "result_ack",
        "resync_request",
        "resync_required",
        "error",
    }
)

COMMAND_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"delivered", "expired"}),
    "delivered": frozenset({"accepted", "expired"}),
    "accepted": frozenset({"running", "expired"}),
    "running": frozenset({"succeeded", "retrying", "failed"}),
    "retrying": frozenset({"running", "expired"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "expired": frozenset(),
}


def _version_key(version: str) -> tuple[int, int]:
    parts = version.split(".")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ContractViolation(f"invalid API version: {version!r}")
    return int(parts[0]), int(parts[1])


def select_api_version(
    core_supported: Iterable[str], node_supported: Iterable[str]
) -> str | None:
    """Select the highest common minor; never negotiate across a major."""

    core = {_version_key(version): version for version in core_supported}
    node = {_version_key(version): version for version in node_supported}
    common = set(core).intersection(node)
    if not common:
        return None
    selected = max(common)
    return core[selected]


def ensure_known_message_type(message: Mapping[str, Any]) -> str:
    """Return a registered message type or reject it without fallback routing."""

    message_type = message.get("type")
    if not isinstance(message_type, str) or message_type not in KNOWN_MESSAGE_TYPES:
        raise UnsupportedMessageType(str(message_type))
    return message_type


def is_command_transition_allowed(current: str, target: str) -> bool:
    """Check the baseline command state machine; same-state writes are idempotent."""

    if current not in COMMAND_TRANSITIONS or target not in COMMAND_TRANSITIONS:
        raise ContractViolation(
            f"unknown command state transition: {current} -> {target}"
        )
    return current == target or target in COMMAND_TRANSITIONS[current]


def _command_fingerprint(message: Mapping[str, Any]) -> tuple[str, str]:
    if ensure_known_message_type(message) != "command":
        raise ContractViolation("replay oracle only accepts command messages")
    payload = message.get("payload")
    if not isinstance(payload, Mapping):
        raise ContractViolation("command payload must be an object")
    command_id = payload.get("command_id")
    if not isinstance(command_id, str) or not command_id:
        raise ContractViolation("command_id is required")
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    return command_id, hashlib.sha256(canonical).hexdigest()


@dataclass(slots=True)
class CommandReplayOracle:
    """Model the required exactly-once observable effect over at-least-once delivery."""

    _fingerprints: dict[str, str] = field(default_factory=dict)

    def record(self, message: Mapping[str, Any]) -> Literal["first_seen", "duplicate"]:
        command_id, fingerprint = _command_fingerprint(message)
        previous = self._fingerprints.get(command_id)
        if previous is None:
            self._fingerprints[command_id] = fingerprint
            return "first_seen"
        if previous != fingerprint:
            raise ContractViolation(
                "same command_id was replayed with a different effect payload"
            )
        return "duplicate"
