from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "infra/nginx/core-control-plane.conf.example"


def test_node_routes_require_verified_client_certificate() -> None:
    config = CONFIG.read_text(encoding="utf-8")

    assert "ssl_verify_client optional;" in config
    assert config.count("if ($ssl_client_verify != SUCCESS) { return 403; }") == 3
    assert config.count('if ($balagan_node_id = "") { return 403; }') == 3
    assert "proxy_set_header X-Balagan-Node-Id $balagan_node_id;" in config
    assert "location = /control/v1/certificate/rotate" in config


def test_public_routes_strip_spoofed_node_identity() -> None:
    config = CONFIG.read_text(encoding="utf-8")

    public_location = config.split("    location / {", 1)[1]
    assert 'proxy_set_header X-Balagan-Node-Id "";' in public_location
    assert "server 127.0.0.1:8080;" in config
