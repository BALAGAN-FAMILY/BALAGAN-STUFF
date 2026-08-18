from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from node_agent.config import NodeAgentConfig

REPO = Path(__file__).resolve().parents[3]
ANSIBLE = REPO / "nodes/ansible"
NODE_AGENT_TEMPLATES = ANSIBLE / "roles/node_agent/templates"
NODE_HEALTHCHECK = REPO / "nodes/ops/balagan-node-healthcheck.sh"
NODE_DEPLOY = REPO / "nodes/ansible/bin/deploy-node"
BASH = shutil.which("bash")
assert BASH is not None


def _environment() -> Environment:
    environment = Environment(
        loader=FileSystemLoader(NODE_AGENT_TEMPLATES),
        undefined=StrictUndefined,
        autoescape=False,
    )
    environment.filters["to_json"] = json.dumps
    environment.filters["comment"] = lambda _value: "# Managed by test"
    return environment


def test_node_agent_config_template_loads(tmp_path: Path) -> None:
    rendered = (
        _environment()
        .get_template("config.yml.j2")
        .render(
            ansible_managed="test",
            node_agent_core_url="https://core.example",
            node_agent_state_dir="/var/lib/balagan/node-agent",
            node_agent_descriptor_dir="/etc/balagan/node-agent/inbounds.d",
            node_agent_name="test-node",
            node_agent_heartbeat_interval_seconds=20,
            node_agent_descriptor_scan_interval_seconds=30,
            node_agent_reconnect_max_seconds=60,
        )
    )
    path = tmp_path / "config.yml"
    path.write_text(rendered, encoding="utf-8")
    config = NodeAgentConfig.load(path)
    assert config.core_url == "https://core.example"
    assert config.node_name == "test-node"


def test_rollout_playbooks_are_serial_and_have_rollback_rescue() -> None:
    for name in ("update-node-components.yml", "rollback-node-components.yml"):
        document = yaml.safe_load((ANSIBLE / "playbooks" / name).read_text())
        play = document[0]
        assert play["serial"] == 1
        assert play["max_fail_percentage"] == 0
        assert play["any_errors_fatal"] is True

    update_tasks = (
        ANSIBLE / "roles/python_component_update/tasks/update.yml"
    ).read_text(encoding="utf-8")
    assert "rescue:" in update_tasks
    assert "Reinstall verified last-known-good wheel" in update_tasks
    assert "Verify rollback health" in update_tasks
    assert "rollback_health_url | default(item.health_url)" in update_tasks
    assert "component_release.health_retries" in update_tasks
    assert update_tasks.count("extra_args: --no-deps") == 2
    assert "ansible.builtin.shell" not in update_tasks


def test_all_role_task_files_are_valid_yaml() -> None:
    for path in (ANSIBLE / "roles").glob("*/tasks/*.yml"):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(document, list), path


def test_node_healthcheck_has_valid_shell_syntax() -> None:
    subprocess.run([BASH, "-n", str(NODE_HEALTHCHECK)], check=True)
    source = NODE_HEALTHCHECK.read_text(encoding="utf-8")
    assert "vpn-agent@xhttp-direct" in source
    assert "vpn-agent@grpc" in source
    assert "9103/health" in source
    assert "8443" in source
    assert "9443" in source
    assert "10443" in source
    assert "2053" in source
    assert "127\\.0\\.0\\.1:2054" in source
    assert "2096" in source
    assert "run -test" in source


def test_one_click_node_deploy_has_valid_shell_syntax() -> None:
    subprocess.run([BASH, "-n", str(NODE_DEPLOY)], check=True)
    source = NODE_DEPLOY.read_text(encoding="utf-8")
    assert "playbooks/site.yml" in source
    assert "playbooks/upgrade-canary.yml" in source
    assert "vpn_agent_wheel_sha256=" in source
    assert "node_agent_wheel_sha256=" in source


def test_local_token_uses_shared_read_only_group() -> None:
    tasks = (ANSIBLE / "roles/vpn_agent/tasks/main.yml").read_text(encoding="utf-8")
    assert 'group: "{{ balagan_node_group }}"' in tasks
    assert 'mode: "0640"' in tasks
    assert "Create shared configuration directories" in tasks
