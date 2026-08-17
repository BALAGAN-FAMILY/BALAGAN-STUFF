from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_public_certificate_playbook_is_safe_and_parseable() -> None:
    path = ROOT / "infra/ansible/playbooks/provision-public-certificate.yml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    play = document[0]
    source = path.read_text(encoding="utf-8")

    assert play["hosts"] == "certificate_hosts"
    assert "--keep-until-expiring" in source
    assert "certbot.timer" in source
    assert "try-reload-or-restart" in source
    assert "host_key_checking = False" not in source
    assert "state: stopped" not in source


def test_core_ingress_exposes_only_acme_under_plain_http() -> None:
    source = (
        ROOT / "infra/nginx/core-control-plane.conf.example"
    ).read_text(encoding="utf-8")
    assert "location ^~ /.well-known/acme-challenge/" in source
    assert "return 301 https://$host$request_uri;" in source
