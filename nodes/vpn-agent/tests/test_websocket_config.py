from pathlib import Path

import pytest
import yaml

from vpn_agent.config import ConfigError, InboundConfig


def test_websocket_configuration_loads(tmp_path: Path):
    path = tmp_path / "inbound.yml"
    data = {
        "inbound": {
            "id": 6,
            "protocol": "vless",
            "network": "ws",
            "security": "tls",
            "listen": {"host": "127.0.0.1", "port": 8004},
            "public": {"host": "cdn.example", "port": 443},
            "websocket": {"path": "/vpn", "host": "origin.example"},
        }
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    config = InboundConfig.load(path)
    assert config.websocket.path == "/vpn"
    assert config.websocket.host == "origin.example"
    del data["inbound"]["websocket"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ConfigError, match="websocket"):
        InboundConfig.load(path)
