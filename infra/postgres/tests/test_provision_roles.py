"""Validation tests; acceptance also runs against synthetic PostgreSQL 16."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "provision_roles", Path(__file__).parents[1] / "provision_roles.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def config():
    return {
        "admin_dsn": "postgresql://postgres@localhost/postgres",
        "databases": [
            {
                "database": "balagan",
                "runtime": "balagan_core_runtime",
                "migrator": "balagan_core_migrate",
                "runtime_password": "a" * 32,
                "migrator_password": "b" * 32,
            },
            {
                "database": "balagan_billing",
                "runtime": "balagan_billing_runtime",
                "migrator": "balagan_billing_migrate",
                "runtime_password": "c" * 32,
                "migrator_password": "d" * 32,
            },
        ],
    }


def test_valid_config():
    module.validate(config())


@pytest.mark.parametrize(
    "identifier",
    [
        "postgres",
        "public",
        "balagan_finance",
        "pg_monitor",
        "bad;DROP ROLE postgres",
        "x",
        "x" * 64,
    ],
)
def test_reject_unsafe_role(identifier):
    value = config()
    value["databases"][0]["runtime"] = identifier
    with pytest.raises(ValueError):
        module.validate(value)


def test_reject_duplicate_roles():
    value = config()
    value["databases"][0]["runtime"] = value["databases"][1]["runtime"]
    with pytest.raises(ValueError):
        module.validate(value)


def test_reject_short_password():
    value = config()
    value["databases"][0]["runtime_password"] = "short"
    with pytest.raises(ValueError):
        module.validate(value)


def test_reject_missing_database():
    value = config()
    value["databases"].pop()
    with pytest.raises(ValueError):
        module.validate(value)
