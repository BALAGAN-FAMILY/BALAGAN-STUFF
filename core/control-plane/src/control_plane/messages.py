from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any


def timestamp(value: datetime | None = None) -> str:
    return (
        (value or datetime.now(UTC)).astimezone(UTC).isoformat().replace("+00:00", "Z")
    )


def envelope(
    *,
    node_id: str | int,
    message_type: str,
    payload: dict[str, Any],
    correlation_id: str | None = None,
) -> dict[str, Any]:
    message: dict[str, Any] = {
        "schema_version": "1.0",
        "api_version": "1.0",
        "type": message_type,
        "message_id": str(uuid.uuid4()),
        "node_id": int(node_id),
        "timestamp": timestamp(),
        "payload": payload,
    }
    if correlation_id is not None:
        message["correlation_id"] = correlation_id
    return message
