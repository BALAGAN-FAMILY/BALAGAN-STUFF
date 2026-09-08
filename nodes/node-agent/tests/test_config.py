from __future__ import annotations

from pathlib import Path

import pytest

from node_agent.config import ConfigError, NodeAgentConfig

REPO = Path(__file__).resolve().parents[3]


def test_example_config_is_safe_and_loadable() -> None:
    config = NodeAgentConfig.load(REPO / "nodes/node-agent/examples/config.yml")
    assert config.core_url == "https://core.example"
    assert config.database_path.name == "journal.sqlite3"
    assert config.heartbeat_interval_seconds == 20
    assert config.certificate_check_interval_seconds == 21600


def test_config_rejects_insecure_core_url_and_string_intervals(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.yml"
    path.write_text(
        """core_url: http://core.example
state_dir: /tmp/state
descriptors_dir: /tmp/descriptors
node_name: test
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="https"):
        NodeAgentConfig.load(path)

    path.write_text(
        """core_url: https://core.example
state_dir: /tmp/state
descriptors_dir: /tmp/descriptors
node_name: test
heartbeat_interval_seconds: "20"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="positive integer"):
        NodeAgentConfig.load(path)
