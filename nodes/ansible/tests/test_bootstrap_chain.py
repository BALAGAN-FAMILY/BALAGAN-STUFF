from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
ANSIBLE = REPO / "nodes/ansible"


def test_numbered_bootstrap_playbooks_are_serial_and_fatal() -> None:
    for number in ("01-prepare-ubuntu", "02-certbot", "03-nginx"):
        document = yaml.safe_load(
            (ANSIBLE / "playbooks" / f"{number}.yml").read_text(encoding="utf-8")
        )
        play = document[0]
        assert play["hosts"] == "vpn_nodes"
        assert play["serial"] == 1
        assert play["max_fail_percentage"] == 0
        assert play["any_errors_fatal"] is True


def test_prepare_reserves_443_and_opens_only_declared_data_ports() -> None:
    defaults = yaml.safe_load(
        (ANSIBLE / "roles/node_prepare/defaults/main.yml").read_text(encoding="utf-8")
    )
    assert defaults["node_public_data_ports"] == [8443, 9443, 10443]
    assert 443 not in defaults["node_public_data_ports"]
    source = (ANSIBLE / "roles/node_prepare/tasks/main.yml").read_text(
        encoding="utf-8"
    )
    assert "upgrade: dist" not in source
    assert "reboot:" not in source


def test_tls_uses_webroot_and_multi_service_renew_hook() -> None:
    tasks = (ANSIBLE / "roles/public_tls/tasks/main.yml").read_text(encoding="utf-8")
    hook = (
        ANSIBLE / "roles/public_tls/templates/renew-hook.sh.j2"
    ).read_text(encoding="utf-8")
    assert "--webroot" in tasks
    assert "--standalone" not in tasks
    assert "certbot.timer" in tasks
    assert "node_tls_reload_services" in hook


def test_node_website_owns_443_without_proxying_vpn_traffic() -> None:
    source = (
        ANSIBLE / "roles/node_web/templates/balagan-node.conf.j2"
    ).read_text(encoding="utf-8")
    assert "listen 443 ssl http2;" in source
    assert "proxy_pass" not in source
    assert ".well-known/acme-challenge/" in source
