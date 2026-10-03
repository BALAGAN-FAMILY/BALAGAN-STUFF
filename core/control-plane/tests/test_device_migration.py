"""Schema smoke for migration 0017 on a disposable SQLite connection."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError


def test_device_migration_adds_block_and_unique_devices(monkeypatch) -> None:
    migration_path = (
        Path(__file__).resolve().parents[1] / "migrations/versions/0017_hwid_devices.py"
    )
    spec = importlib.util.spec_from_file_location(
        "device_migration_0017", migration_path
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine("sqlite+pysqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE subscriptions (id BIGINT PRIMARY KEY)"))
        operations = Operations(MigrationContext.configure(connection))
        monkeypatch.setattr(migration, "op", operations)
        migration.upgrade()
        assert "device_blocked_at" in {
            column["name"]
            for column in inspect(connection).get_columns("subscriptions")
        }
        assert "subscription_devices" in inspect(connection).get_table_names()
        connection.execute(text("INSERT INTO subscriptions(id) VALUES (1)"))
        connection.execute(
            text(
                "INSERT INTO subscription_devices "
                "(id, subscription_id, hwid_digest, created_at, updated_at) "
                "VALUES (1, 1, :digest, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ),
            {"digest": "a" * 64},
        )
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO subscription_devices "
                    "(id, subscription_id, hwid_digest, created_at, updated_at) "
                    "VALUES (2, 1, :digest, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {"digest": "a" * 64},
            )
        migration.downgrade()
        assert "subscription_devices" not in inspect(connection).get_table_names()
        assert "device_blocked_at" not in {
            column["name"]
            for column in inspect(connection).get_columns("subscriptions")
        }
    engine.dispose()
