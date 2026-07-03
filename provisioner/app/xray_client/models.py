from dataclasses import dataclass
from datetime import datetime, timezone


def _parse_xray_uuid(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        raw = value.get("uuid") or value.get("id")
        if isinstance(raw, str):
            return raw
    return ""


@dataclass
class XrayClientInfo:
    xray_uuid: str
    email: str
    enabled: bool
    expiry_time_ms: int
    limit_ip: int = 2
    flow: str = "xtls-rprx-vision"

    @classmethod
    def from_dict(cls, data: dict) -> "XrayClientInfo":
        return cls(
            xray_uuid=_parse_xray_uuid(data.get("id", "")),
            email=data.get("email", ""),
            enabled=data.get("enable", True),
            expiry_time_ms=data.get("expiryTime", 0),
            limit_ip=data.get("limitIp", 2),
            flow=data.get("flow", "xtls-rprx-vision"),
        )

    @property
    def expires_at(self) -> datetime | None:
        if not self.expiry_time_ms:
            return None
        return datetime.fromtimestamp(self.expiry_time_ms / 1000, tz=timezone.utc)
