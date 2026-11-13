from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from node_agent.config import NodeAgentConfig

REPO = Path(__file__).resolve().parents[3]
ANSIBLE = REPO / "nodes/ansible"
NODE_AGENT_TEMPLATES = ANSIBLE / "roles/node_agent/templates"
NODE_HEALTHCHECK = REPO / "nodes/ops/balagan-node-healthcheck.sh"
NODE_DEPLOY = REPO / "nodes/ansible/bin/deploy-node"
NODE_BUNDLE = REPO / "nodes/ansible/bin/generate-node-bundle"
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
            node_agent_certificate_renew_before_days=7,
            node_agent_certificate_check_interval_seconds=21600,
        )
    )
    path = tmp_path / "config.yml"
    path.write_text(rendered, encoding="utf-8")
    config = NodeAgentConfig.load(path)
    assert config.core_url == "https://core.example"
    assert config.node_name == "test-node"
    assert config.certificate_renew_before_days == 7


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
    assert "docker compose" in source
    assert "vpn_agent_xhttp_direct" in source
    assert "vpn_agent_grpc" in source
    assert "9103/health" in source
    assert "8443" in source
    assert "9443" in source
    assert "10443" in source
    assert "5443" in source
    assert 'required_udp_data_ports="${BALAGAN_REQUIRED_UDP_DATA_PORTS-5443}"' in source
    assert "6443" in source
    assert "2053" in source
    assert "127\\.0\\.0\\.1:2054" in source
    assert "2096" in source
    assert "run -test" in source


def test_node_smoke_runs_healthcheck_through_its_systemd_environment() -> None:
    tasks = (ANSIBLE / "roles/node_smoke/tasks/main.yml").read_text(
        encoding="utf-8"
    )
    assert "Reload systemd before running the healthcheck" in tasks
    assert "- systemctl\n      - start\n      - balagan-node-healthcheck.service" in tasks
    assert "- /usr/local/sbin/balagan-node-healthcheck" not in tasks


def test_one_click_node_deploy_has_valid_shell_syntax() -> None:
    subprocess.run([BASH, "-n", str(NODE_DEPLOY)], check=True)
    source = NODE_DEPLOY.read_text(encoding="utf-8")
    assert "playbooks/site.yml" in source
    assert "playbooks/upgrade-canary.yml" in source
    assert "vpn_agent_context_archive=" in source
    assert "node_agent_context_archive=" in source
    assert 'repo_dir/.venv/bin/python' in source
    assert 'repo_dir/.venv/bin/ansible-playbook' in source
    assert "BALAGAN_NODE_ENROLLMENT_TOKEN" in source
    assert "BALAGAN_CORE_ADMIN_KEY" in source
    assert '--extra-vars "@$enrollment_vars"' in source


def test_node_agent_certificate_rotation_is_automatic() -> None:
    source = (REPO / "nodes/node-agent/src/node_agent/cli.py").read_text(
        encoding="utf-8"
    )
    compose = (
        ANSIBLE / "roles/vpn_agent/templates/docker-compose.yml.j2"
    ).read_text(encoding="utf-8")
    deploy_tasks = (
        ANSIBLE / "roles/vpn_agent/tasks/main.yml"
    ).read_text(encoding="utf-8")
    assert "_watch_certificate_rotation" in source
    assert "certificate_check_interval_seconds" in source
    assert "stop_event.set()" in source
    assert "restart: unless-stopped" in compose
    node_agent_definition = compose.split("{% for agent", maxsplit=1)[0]
    assert ":/etc/vpn-agents:ro" in node_agent_definition
    assert "build\n      - \"vpn_agent_" in deploy_tasks
    assert "Start local vpn-agent containers without restarting Node Agent" in deploy_tasks
    assert "--force-recreate" not in deploy_tasks


def test_private_node_bundle_generator_creates_deployable_unique_node(
    tmp_path: Path,
) -> None:
    output = tmp_path / "private-node"
    subprocess.run(
        [
            sys.executable,
            str(NODE_BUNDLE),
            "--name",
            "ru-02",
            "--ip",
            "192.0.2.20",
            "--domain",
            "neth2.example.com",
            "--cdn-domain",
            "cdn-neth2.example.com",
            "--acme-email",
            "operator@example.com",
            "--output-dir",
            str(output),
        ],
        check=True,
        env={**os.environ, "PATH": os.environ["PATH"]},
    )
    variables = yaml.safe_load((output / "node.yml").read_text(encoding="utf-8"))
    inventory = (output / "hosts.ini").read_text(encoding="utf-8")

    assert variables["node_agent_name"] == "ru-02"
    assert variables["xhttp_proxy_enabled"] is True
    assert variables["vpn_agent_local_token"].startswith("replace-with-") is False
    assert all(
        item["instance_id"].startswith("ru-02-")
        for item in variables["vpn_agent_instances"]
    )
    assert "ansible_host=192.0.2.20" in inventory
    assert (output / "node.yml").stat().st_mode & 0o077 == 0


def test_local_token_uses_shared_read_only_group() -> None:
    tasks = (ANSIBLE / "roles/vpn_agent/tasks/main.yml").read_text(encoding="utf-8")
    assert 'group: "10001"' in tasks
    assert 'mode: "0640"' in tasks
    assert "Create shared Docker vpn-agent directories" in tasks
    assert tasks.count("no_log: true") >= 4
