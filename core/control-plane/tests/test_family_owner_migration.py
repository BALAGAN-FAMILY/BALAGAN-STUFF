"""Run against a disposable PostgreSQL with BALAGAN_TEST_POSTGRES_URL."""

import importlib.util
import os
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError


@pytest.fixture
def migration_db():
    url = os.environ.get("BALAGAN_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("requires a disposable PostgreSQL")
    engine = create_engine(url)
    schema = "family_owner_test_" + uuid.uuid4().hex
    with engine.connect() as connection:
        transaction = connection.begin()
        # Generated identifier only; rollback removes all test objects.
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        connection.execute(
            text("""
            CREATE TABLE subscriptions (
                id BIGINT PRIMARY KEY, kind VARCHAR(16) NOT NULL,
                status VARCHAR(16) NOT NULL, family_label VARCHAR(80),
                public_token TEXT NOT NULL
            )
        """)
        )
        connection.execute(
            text("""
            CREATE UNIQUE INDEX uq_subscriptions_active_family_label
            ON subscriptions (family_label)
            WHERE kind = 'family' AND status = 'active'
        """)
        )
        try:
            yield connection
        finally:
            transaction.rollback()
    engine.dispose()


def migration(connection, owner):
    path = Path(__file__).parents[1] / "migrations/versions/0015_family_owner.py"
    spec = importlib.util.spec_from_file_location("family_owner_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = Operations(MigrationContext.configure(connection))
    args = {} if owner is None else {"family_legacy_owner_telegram_id": owner}
    module.context = SimpleNamespace(
        get_x_argument=lambda **_: args, is_offline_mode=lambda: False
    )
    return module


def seed(connection):
    connection.execute(
        text("""
        INSERT INTO subscriptions VALUES
        (1, 'family', 'active', 'mama', 'unchanged-active-token'),
        (2, 'family', 'deleted', 'papa', 'unchanged-deleted-token'),
        (3, 'regular', 'active', NULL, 'unchanged-regular-token')
    """)
    )


def test_owner_backfill_preserves_tokens_and_scopes_unique_labels(migration_db):
    seed(migration_db)
    module = migration(migration_db, "5000000001")
    module.upgrade()
    rows = migration_db.execute(
        text("""
        SELECT id, family_owner_telegram_id, public_token
        FROM subscriptions ORDER BY id
    """)
    ).all()
    assert rows == [
        (1, 5000000001, "unchanged-active-token"),
        (2, 5000000001, "unchanged-deleted-token"),
        (3, None, "unchanged-regular-token"),
    ]
    insert = text("""
        INSERT INTO subscriptions
        (id, kind, status, family_label, public_token, family_owner_telegram_id)
        VALUES (:id, 'family', 'active', 'mama', 'another-token', :owner)
    """)
    with pytest.raises(IntegrityError), migration_db.begin_nested():
        migration_db.execute(insert, {"id": 4, "owner": 5000000001})
    migration_db.execute(insert, {"id": 4, "owner": 456})
    with pytest.raises(IntegrityError), migration_db.begin_nested():
        module.downgrade()
    assert "family_owner_telegram_id" in {
        column["name"] for column in inspect(migration_db).get_columns("subscriptions")
    }
    migration_db.execute(text("UPDATE subscriptions SET status='deleted' WHERE id=4"))
    module.downgrade()
    assert "family_owner_telegram_id" not in {
        column["name"] for column in inspect(migration_db).get_columns("subscriptions")
    }


@pytest.mark.parametrize("owner", [None, "0", "-1", "invalid", str(2**63)])
def test_invalid_backfill_stops_before_schema_changes(migration_db, owner):
    seed(migration_db)
    with pytest.raises(RuntimeError):
        migration(migration_db, owner).upgrade()
    assert "family_owner_telegram_id" not in {
        column["name"] for column in inspect(migration_db).get_columns("subscriptions")
    }


def test_empty_database_does_not_need_legacy_owner(migration_db):
    migration(migration_db, None).upgrade()
    assert "family_owner_telegram_id" in {
        column["name"] for column in inspect(migration_db).get_columns("subscriptions")
    }
