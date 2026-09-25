from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
ANSIBLE = REPO / "nodes/ansible"


def test_numbered_bootstrap_playbooks_are_serial_and_fatal() -> None:
    for number in (
        "01-prepare-ubuntu",
        "02-certbot",
        "03-nginx",
        "04-x-ui-install",
        "05-vpn-agent",
        "06-node-agent",
        "07-smoke-test",
    ):
        document = yaml.safe_load(
            (ANSIBLE / "playbooks" / f"{number}.yml").read_text(encoding="utf-8")
        )
        play = document[0]
        assert play["hosts"] == "vpn_nodes"
        assert play["serial"] == 1
        assert play["max_fail_percentage"] == 0
        assert play["any_errors_fatal"] is True


def test_node_agent_allows_public_core_tls_without_private_ca() -> None:
    defaults = yaml.safe_load(
        (ANSIBLE / "roles/node_agent/defaults/main.yml").read_text(encoding="utf-8")
    )
    tasks = (ANSIBLE / "roles/node_agent/tasks/main.yml").read_text(encoding="utf-8")
    assert defaults["node_agent_ca_bundle_path"] == ""
    assert "when: node_agent_ca_bundle_path | length > 0" in tasks


def test_prepare_reserves_443_and_opens_only_declared_data_ports() -> None:
    defaults = yaml.safe_load(
        (ANSIBLE / "roles/node_prepare/defaults/main.yml").read_text(encoding="utf-8")
    )
    assert defaults["node_public_data_ports"] == [8443, 9443, 10443, 6443]
    assert defaults["node_public_udp_ports"] == [5443]
    assert defaults["node_public_management_ports"] == [2053]
    assert "python3.12" in defaults["node_base_packages"]
    assert "python3.12-venv" in defaults["node_base_packages"]
    assert 443 not in defaults["node_public_data_ports"]
    source = (ANSIBLE / "roles/node_prepare/tasks/main.yml").read_text(encoding="utf-8")
    assert "upgrade: dist" not in source
    assert "reboot:" not in source


def test_tls_uses_webroot_and_multi_service_renew_hook() -> None:
    tasks = (ANSIBLE / "roles/public_tls/tasks/main.yml").read_text(encoding="utf-8")
    hook = (ANSIBLE / "roles/public_tls/templates/renew-hook.sh.j2").read_text(
        encoding="utf-8"
    )
    assert "--webroot" in tasks
    assert "--standalone" not in tasks
    assert "certbot" in tasks and "reconfigure" in tasks
    assert "authenticator = standalone" in tasks
    assert "certbot.timer" in tasks
    assert "node_tls_reload_services" in hook
    assert "node_tls_additional_domains" in tasks


def test_node_website_owns_443_without_proxying_vpn_traffic() -> None:
    source = (ANSIBLE / "roles/node_web/templates/balagan-node.conf.j2").read_text(
        encoding="utf-8"
    )
    assert "listen 443 ssl http2;" in source
    assert "listen {{ node_xui_public_port }} ssl;" in source
    assert "proxy_pass http://127.0.0.1:{{ node_xui_internal_port }};" in source
    assert "8443" not in source
    assert "9443" not in source
    assert "10443" not in source
    assert ".well-known/acme-challenge/" in source


def test_node_nginx_optionally_adds_the_cdn_virtual_host() -> None:
    playbook = yaml.safe_load(
        (ANSIBLE / "playbooks/03-nginx.yml").read_text(encoding="utf-8")
    )[0]
    roles = playbook["roles"]
    assert roles[0] == "node_web"
    assert roles[1]["role"] == "xhttp_proxy"
    assert "xhttp_proxy_enabled" in roles[1]["when"]


def test_subscription_edge_is_optional_and_proxied_only_from_loopback() -> None:
    nginx = (ANSIBLE / "roles/node_web/templates/balagan-node.conf.j2").read_text(
        encoding="utf-8"
    )
    assert "location ^~ /subscription/" in nginx
    assert "proxy_pass http://127.0.0.1:2096;" in nginx
    for role, template in (
        ("node_agent", "docker-compose.node.yml.j2"),
        ("vpn_agent", "docker-compose.yml.j2"),
    ):
        source = (ANSIBLE / "roles" / role / "templates" / template).read_text(
            encoding="utf-8"
        )
        assert "node_agent_subscription_edge_enabled | default(false)" in source
        assert "subscription-edge" in source
        assert "node_agent_state_dir" in source


def test_node_website_can_route_cdn_origin_when_provider_rewrites_host() -> None:
    source = (ANSIBLE / "roles/node_web/templates/balagan-node.conf.j2").read_text(
        encoding="utf-8"
    )
    assert "xhttp_proxy_origin_alias_enabled" in source
    assert "location ^~ {{ instance.path }}" in source
    assert (
        "proxy_pass http://{{ instance.upstream_host }}:{{ instance.upstream_port }};"
        in source
    )
    assert "if ($request_method = OPTIONS)" in source
    assert "proxy_method $balagan_origin_method;" in source


def test_xui_is_pinned_and_published_only_through_nginx() -> None:
    defaults = yaml.safe_load(
        (ANSIBLE / "roles/xui/defaults/main.yml").read_text(encoding="utf-8")
    )
    tasks = (ANSIBLE / "roles/xui/tasks/main.yml").read_text(encoding="utf-8")
    assert defaults["xui_version"] == "3.6.0"
    assert defaults["xui_artifact_sha256"].startswith("sha256:")
    assert defaults["xray_version"] == "26.6.27"
    assert defaults["xray_artifact_url"].endswith("/Xray-linux-64.zip")
    assert defaults["xray_artifact_sha256"] == (
        "sha256:b3e5902d06d6282fe53cfa2fc426058b9aeaa429b2c812e20887cd47f26d08bf"
    )
    assert defaults["xui_panel_public_port"] == 2053
    assert defaults["xui_panel_internal_port"] == 2054
    assert defaults["xui_panel_listen_ip"] == "127.0.0.1"
    assert "raw.githubusercontent.com" not in tasks
    assert "install.sh" not in tasks
    assert "no_log: true" in tasks
    assert "subEnable" in tasks
    assert "ON CONFLICT" not in tasks
    assert "WHERE NOT EXISTS" in tasks
    assert "Probe the enforced loopback x-ui listener" in tasks
    assert "Preserve current Xray binary before replacement" in tasks
    assert "Verify the pinned Xray version after service startup" in tasks


def test_site_runs_clean_install_in_numbered_order() -> None:
    site = yaml.safe_load((ANSIBLE / "playbooks/site.yml").read_text(encoding="utf-8"))
    assert [item["import_playbook"] for item in site] == [
        "01-prepare-ubuntu.yml",
        "02-certbot.yml",
        "03-nginx.yml",
        "04-x-ui-install.yml",
        "06-node-agent.yml",
        "05-vpn-agent.yml",
        "07-smoke-test.yml",
    ]


def test_legacy_upgrade_moves_xray_before_nginx_claims_443() -> None:
    upgrade = yaml.safe_load(
        (ANSIBLE / "playbooks/upgrade-canary.yml").read_text(encoding="utf-8")
    )
    order = [item["import_playbook"] for item in upgrade]
    assert order.index("06-node-agent.yml") < order.index("05-vpn-agent.yml")
    assert order.index("05-vpn-agent.yml") < order.index("03-nginx.yml")


def test_resolved_inbound_values_are_passed_to_agent_and_smoke_roles() -> None:
    reconcile = (ANSIBLE / "roles/xui_inbounds/tasks/main.yml").read_text(
        encoding="utf-8"
    )
    agent = (ANSIBLE / "roles/vpn_agent/tasks/main.yml").read_text(encoding="utf-8")
    smoke = (ANSIBLE / "roles/node_smoke/tasks/main.yml").read_text(encoding="utf-8")
    assert "vpn_agent_resolved_instances:" in reconcile
    assert "vpn_agent_resolved_instances | default(vpn_agent_instances)" in agent
    assert "vpn_agent_resolved_instances | default(vpn_agent_instances)" in smoke


def test_reality_targets_are_probed_before_inbound_reconcile() -> None:
    tasks = (ANSIBLE / "roles/xui_inbounds/tasks/main.yml").read_text(encoding="utf-8")
    defaults = yaml.safe_load(
        (ANSIBLE / "roles/xui_inbounds/defaults/main.yml").read_text(encoding="utf-8")
    )
    rejected = tasks.index("Reject REALITY targets with known handshake failures")
    tls_probe = tasks.index("Verify declared REALITY targets with Xray TLS probe")
    alpn_probe = tasks.index("Verify declared REALITY targets negotiate HTTP/2")
    reconcile = tasks.index("Reconcile declared x-ui inbounds")
    assert rejected < reconcile
    assert tls_probe < reconcile
    assert alpn_probe < reconcile
    assert defaults["xui_reality_rejected_targets"] == ["www.microsoft.com"]
    assert "tls\n      - ping" in tasks
    assert "ALPN protocol: h2" in tasks
