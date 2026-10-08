from pathlib import Path

from jinja2 import Environment, StrictUndefined

REPO = Path(__file__).resolve().parents[3]


def _render(relative_path: str, **variables: object) -> str:
    environment = Environment(undefined=StrictUndefined, autoescape=False)
    environment.filters["bool"] = bool
    environment.filters["comment"] = lambda _value: "# Managed by contract test"
    source = (REPO / relative_path).read_text(encoding="utf-8")
    return environment.from_string(source).render(ansible_managed="test", **variables)


def test_core_subscription_maintenance_closes_both_url_forms() -> None:
    path = "infra/ansible/roles/core_tls/templates/core.conf.j2"
    common = {
        "core_domain": "core.example",
        "core_acme_webroot": "/var/www/acme",
        "core_ca_cert": "/etc/balagan/ca.pem",
    }
    closed = _render(path, **common, core_subscription_maintenance=True)
    opened = _render(path, **common, core_subscription_maintenance=False)
    closed_location = closed.split("location ~ ^/subscriptions?/ {")[1].split("}")[0]
    open_location = opened.split("location ~ ^/subscriptions?/ {")[1].split("}")[0]
    assert "access_log off;" in closed_location
    assert "return 503;" in closed_location
    assert "proxy_pass" not in closed_location
    assert "access_log off;" in open_location
    assert "proxy_pass http://127.0.0.1:8080;" in open_location


def test_msk1_subscription_maintenance_keeps_edge_fail_closed() -> None:
    path = "nodes/ansible/roles/node_web/templates/balagan-node.conf.j2"
    common = {
        "node_domain": "msk1.example",
        "node_acme_webroot": "/var/www/acme",
        "node_web_root": "/var/www/website",
        "node_xui_public_port": 2053,
        "node_xui_internal_port": 2054,
        "node_agent_subscription_edge_enabled": True,
    }
    closed = _render(path, **common, node_agent_subscription_maintenance=True)
    opened = _render(path, **common, node_agent_subscription_maintenance=False)
    closed_location = closed.split("location ^~ /subscription/ {")[1].split("}")[0]
    open_location = opened.split("location ^~ /subscription/ {")[1].split("}")[0]
    assert "access_log off;" in closed_location
    assert "return 503;" in closed_location
    assert "proxy_pass" not in closed_location
    assert "access_log off;" in open_location
    assert "proxy_pass http://127.0.0.1:2096;" in open_location
