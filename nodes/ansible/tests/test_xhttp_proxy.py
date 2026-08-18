from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

REPO = Path(__file__).resolve().parents[3]
TEMPLATES = REPO / "nodes/ansible/roles/xhttp_proxy/templates"


def test_xhttp_proxy_renders_only_loopback_upstreams() -> None:
    environment = Environment(
        loader=FileSystemLoader(TEMPLATES),
        undefined=StrictUndefined,
        autoescape=False,
    )
    environment.filters["comment"] = lambda _value: "# Managed by test"
    rendered = environment.get_template("xhttp-origin.conf.j2").render(
        ansible_managed="test",
        xhttp_proxy_domain="cdn.example",
        xhttp_proxy_tls_certificate="/test/fullchain.pem",
        xhttp_proxy_tls_private_key="/test/privkey.pem",
        xhttp_proxy_static_root="/var/www/balagan",
        xhttp_proxy_instances=[
            {
                "instance_id": "test-xhttp-cdn",
                "path": "/api-test",
                "upstream_host": "127.0.0.1",
                "upstream_port": 8003,
            }
        ],
    )
    assert "server_name cdn.example;" in rendered
    assert "location ^~ /api-test" in rendered
    assert "proxy_pass http://127.0.0.1:8003;" in rendered
    assert "location = /cdn-check" in rendered
    assert "proxy_request_buffering off;" in rendered
    assert "production.example" not in rendered


def test_xhttp_method_map_preserves_non_options_methods() -> None:
    environment = Environment(
        loader=FileSystemLoader(TEMPLATES),
        undefined=StrictUndefined,
        autoescape=False,
    )
    environment.filters["comment"] = lambda _value: "# Managed by test"
    rendered = environment.get_template("xhttp-method.conf.j2").render(
        ansible_managed="test"
    )
    assert "default  $request_method;" in rendered
    assert "OPTIONS  POST;" in rendered
