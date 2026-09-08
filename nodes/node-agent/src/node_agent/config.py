from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yaml


class ConfigError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class NodeAgentConfig:
    core_url: str
    state_dir: Path
    descriptors_dir: Path
    node_name: str
    node_id: str | None = None
    heartbeat_interval_seconds: int = 20
    descriptor_scan_interval_seconds: int = 30
    reconnect_max_seconds: int = 60
    certificate_renew_before_days: int = 7
    certificate_check_interval_seconds: int = 21600

    @property
    def database_path(self) -> Path:
        return self.state_dir / "journal.sqlite3"

    @property
    def private_key_path(self) -> Path:
        return self.state_dir / "identity/node.key"

    @property
    def certificate_path(self) -> Path:
        return self.state_dir / "identity/node.crt"

    @property
    def ca_path(self) -> Path:
        return self.state_dir / "identity/ca.crt"

    @property
    def enrollment_token_path(self) -> Path:
        return self.state_dir / "enrollment.token"

    @classmethod
    def load(cls, path: Path) -> NodeAgentConfig:
        try:
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise ConfigError(f"cannot load {path}: {exc}") from exc
        if not isinstance(document, dict):
            raise ConfigError("node-agent config must be a YAML object")

        core_url = _required_string(document, "core_url")
        parsed = urlparse(core_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ConfigError("core_url must be an absolute https URL")
        heartbeat = _positive_int(document, "heartbeat_interval_seconds", 20)
        scan_interval = _positive_int(document, "descriptor_scan_interval_seconds", 30)
        reconnect_max = _positive_int(document, "reconnect_max_seconds", 60)
        renew_before = _positive_int(document, "certificate_renew_before_days", 7)
        certificate_check_interval = _positive_int(
            document, "certificate_check_interval_seconds", 21600
        )
        return cls(
            core_url=core_url.rstrip("/"),
            state_dir=Path(_required_string(document, "state_dir")),
            descriptors_dir=Path(_required_string(document, "descriptors_dir")),
            node_name=_required_string(document, "node_name"),
            node_id=document.get("node_id"),
            heartbeat_interval_seconds=heartbeat,
            descriptor_scan_interval_seconds=scan_interval,
            reconnect_max_seconds=reconnect_max,
            certificate_renew_before_days=renew_before,
            certificate_check_interval_seconds=certificate_check_interval,
        )


def _required_string(document: dict, key: str) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{key} must be a non-empty string")
    return value


def _positive_int(document: dict, key: str, default: int) -> int:
    value = document.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"{key} must be a positive integer")
    return value
