from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any


def envelope(
    *,
    node_id: str | int,
    message_type: str,
    payload: dict[str, Any],
    correlation_id: str | None = None,
    api_version: str = "1.0",
    schema_version: str = "1.0",
) -> dict[str, Any]:
    message: dict[str, Any] = {
        "schema_version": schema_version,
        "api_version": api_version,
        "type": message_type,
        "message_id": str(uuid.uuid4()),
        "node_id": int(node_id),
        "timestamp": timestamp(),
        "payload": payload,
    }
    if correlation_id:
        message["correlation_id"] = correlation_id
    return message


def timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
