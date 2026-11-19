import json
from pathlib import Path

import pytest
import yaml

from vpn_agent.config import ConfigError, load_settings


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


@pytest.fixture
def base_dir(tmp_path: Path) -> Path:
    return tmp_path / "vpn-agents"


@pytest.fixture
def xui_config_path(tmp_path: Path) -> Path:
    path = tmp_path / "xui_api_config.json"
    path.write_text(
        json.dumps(
            {
                "api_token": "secret-token",
                "port": 2053,
                "web_base_path": "abc123",
                "local_api_url": "http://127.0.0.1:2053",
                "domain_name": "panel.example.com",
            }
        ),
        encoding="utf-8",
    )
    return path


def _write_valid_agent(base_dir: Path, agent_type: str = "vless") -> None:
    agent_dir = base_dir / agent_type
    secrets_dir = base_dir / "secrets"
    secrets_dir.mkdir(parents=True, exist_ok=True)
    (secrets_dir / "backend_token").write_text("bt-123", encoding="utf-8")

    _write_yaml(
        agent_dir / "config.yml",
        {
            "agent": {"id": "de01-vless"},
            "backend": {
                "url": "https://api.balaganet.site",
                "token_file": str(secrets_dir / "backend_token"),
            },
        },
    )
    _write_yaml(
        agent_dir / "inbound.yml",
        {
            "inbound": {
                "id": 5,
                "protocol": "vless",
                "listen": {"host": "0.0.0.0", "port": 443},
                "public": {"host": "de.balaganet.site", "port": 443},
                "network": "tcp",
                "security": "reality",
                "reality": {
                    "sni": "www.microsoft.com",
                    "fingerprint": "chrome",
                    "public_key": "PBK",
                    "short_id": "SID",
                },
                "client": {"flow": "xtls-rprx-vision"},
            }
        },
    )


def test_load_settings_happy_path(base_dir, xui_config_path):
    _write_valid_agent(base_dir, "vless")
    settings = load_settings(
        base_dir=base_dir, agent_type="vless", xui_config_path=xui_config_path
    )

    assert settings.agent.id == "de01-vless"
    assert settings.backend.url == "https://api.balaganet.site"
    assert settings.backend_token == "bt-123"
    assert settings.inbound.id == 5
    assert settings.inbound.reality.public_key == "PBK"
    assert settings.xui.api_token == "secret-token"
    assert settings.xui.local_api_url == "http://127.0.0.1:2053"


def test_missing_agent_dir_raises(base_dir, xui_config_path):
    with pytest.raises(ConfigError, match="директория агента не найдена"):
        load_settings(
            base_dir=base_dir, agent_type="ghost", xui_config_path=xui_config_path
        )


def test_xui_section_in_config_yml_is_rejected(base_dir, xui_config_path):
    _write_valid_agent(base_dir, "vless")
    cfg_path = base_dir / "vless" / "config.yml"
    data = yaml.safe_load(cfg_path.read_text())
    data["xui"] = {"username": "admin", "password": "admin"}
    cfg_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    with pytest.raises(ConfigError, match="запрещена в config.yml"):
        load_settings(
            base_dir=base_dir, agent_type="vless", xui_config_path=xui_config_path
        )


def test_reality_security_without_reality_section_raises(base_dir, xui_config_path):
    _write_valid_agent(base_dir, "vless")
    inbound_path = base_dir / "vless" / "inbound.yml"
    data = yaml.safe_load(inbound_path.read_text())
    del data["inbound"]["reality"]
    inbound_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    with pytest.raises(ConfigError, match="security=reality"):
        load_settings(
            base_dir=base_dir, agent_type="vless", xui_config_path=xui_config_path
        )


def test_missing_backend_token_file_raises(base_dir, xui_config_path):
    _write_valid_agent(base_dir, "vless")
    (base_dir / "secrets" / "backend_token").unlink()

    with pytest.raises(ConfigError, match="файл секрета не найден"):
        load_settings(
            base_dir=base_dir, agent_type="vless", xui_config_path=xui_config_path
        )


def test_missing_xui_config_raises(base_dir, tmp_path):
    _write_valid_agent(base_dir, "vless")
    missing_xui = tmp_path / "no_such_file.json"

    with pytest.raises(ConfigError, match="файл не найден"):
        load_settings(
            base_dir=base_dir, agent_type="vless", xui_config_path=missing_xui
        )


def test_http_api_rejects_non_loopback_and_string_port(base_dir, xui_config_path):
    _write_valid_agent(base_dir, "vless")
    cfg_path = base_dir / "vless" / "config.yml"
    data = yaml.safe_load(cfg_path.read_text())
    data["http"] = {"listen_host": "0.0.0.0", "listen_port": 9101}
    cfg_path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ConfigError, match="loopback"):
        load_settings(
            base_dir=base_dir, agent_type="vless", xui_config_path=xui_config_path
        )

    data["http"] = {"listen_host": "127.0.0.1", "listen_port": "9101"}
    cfg_path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ConfigError, match="должен быть integer"):
        load_settings(
            base_dir=base_dir, agent_type="vless", xui_config_path=xui_config_path
        )


def test_public_probe_must_be_an_https_url(base_dir, xui_config_path):
    _write_valid_agent(base_dir, "vless")
    inbound_path = base_dir / "vless" / "inbound.yml"
    data = yaml.safe_load(inbound_path.read_text())
    data["inbound"]["public_probe"] = {"url": "http://cdn.example/api-test"}
    inbound_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    with pytest.raises(ConfigError, match="HTTPS URL"):
        load_settings(
            base_dir=base_dir, agent_type="vless", xui_config_path=xui_config_path
        )
