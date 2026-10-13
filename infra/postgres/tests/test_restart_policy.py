"""Guard the base Compose, not only an optional production override."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def service(name):
    source = (ROOT / "docker-compose.yml").read_text()
    return re.split(r"\n  [a-z_]+:\n", source.split(f"  {name}:\n", 1)[1])[0]


def test_postgres_base_restart_and_readiness():
    postgres = service("postgres")
    assert re.search(r"^    restart: unless-stopped$", postgres, re.MULTILINE)
    assert "pg_isready -U postgres -d balagan" in postgres
    assert "healthcheck:" in postgres


def test_core_waits_for_database():
    assert "postgres: {condition: service_healthy}" in service("core")


def test_billing_waits_for_database():
    assert "postgres: {condition: service_healthy}" in service("billing")
