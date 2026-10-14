"""Migration-only acceptance, not a deployment. Use a disposable PostgreSQL."""

import os
import secrets
import subprocess
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.skipif(
    not os.environ.get("BALAGAN_MIGRATION_TEST_ADMIN_DSN"),
    reason="Disposable PostgreSQL required",
)
@pytest.mark.parametrize(
    "directory,key,head",
    [
        ("control-plane", "BALAGAN_CORE_DATABASE_URL", "0020"),
        ("billing", "BALAGAN_BILLING_DATABASE_URL", "billing_0017"),
    ],
)
def test_full_migration_chain_and_repeat(directory, key, head):
    admin = conninfo_to_dict(os.environ["BALAGAN_MIGRATION_TEST_ADMIN_DSN"])
    database = "t_migrations_" + secrets.token_hex(8)
    with psycopg.connect(
        **(admin | {"dbname": "postgres"}), autocommit=True
    ) as cluster:
        cluster.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            # Generated test credentials are never production secrets.
            host = admin.get("host", "127.0.0.1")
            port = admin.get("port", "5432")
            user = admin.get("user", "postgres")
            password = admin.get("password", "")
            from urllib.parse import quote

            url = f"postgresql+psycopg://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}/{database}"
            env = os.environ | {
                key: url,
                "PYTHONPATH": str(ROOT / "core" / directory / "src"),
                "BALAGAN_BILLING_APP_ENV": "test",
                "BALAGAN_BILLING_PROVIDER": "test",
                "BALAGAN_BILLING_SERVICE_API_KEY": "synthetic-test-key",
                "BALAGAN_BILLING_CORE_ADMIN_KEY": "synthetic-test-key",
                "BALAGAN_BILLING_TEST_SIGNING_KEY": "synthetic-test-key",
            }
            previous = "0018" if directory == "control-plane" else "billing_0015"
            result = subprocess.run(
                ["alembic", "upgrade", previous],
                cwd=ROOT / "core" / directory,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert result.returncode == 0, result.stderr
            with psycopg.connect(**(admin | {"dbname": database})) as conn:
                if directory == "control-plane":
                    user_id = conn.execute(
                        "INSERT INTO users (created_at, updated_at) "
                        "VALUES (now(), now()) RETURNING id"
                    ).fetchone()[0]
                    conn.execute(
                        "INSERT INTO subscriptions "
                        "(user_id, status, generation, access_tier, kind, "
                        "created_at, updated_at) VALUES "
                        "(%s, 'active', 1, 'regions', 'regular', now(), now())",
                        (user_id,),
                    )
                    conn.execute(
                        "INSERT INTO subscriptions "
                        "(user_id, status, generation, access_tier, kind, "
                        "family_label, created_at, updated_at) VALUES "
                        "(%s, 'active', 1, 'regions', 'family', 'test', now(), now())",
                        (user_id,),
                    )
                else:
                    conn.execute(
                        "INSERT INTO plans (code, display_name, access_tier, "
                        "duration_days, price_rubles, sort_order, active) VALUES "
                        "('reg_m1', 'Legacy regions', 'regions', 30, 300, 1, true) "
                        "ON CONFLICT (code) DO NOTHING"
                    )
                    conn.execute(
                        "INSERT INTO subscriptions "
                        "(telegram_id, status, plan_code, issued_by, "
                        "created_at, updated_at) VALUES "
                        "(123456789, 'active', 'reg_m1', 'test', now(), now())"
                    )
            for _ in range(2):
                result = subprocess.run(
                    ["alembic", "upgrade", "head"],
                    cwd=ROOT / "core" / directory,
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert result.returncode == 0, result.stderr
            with psycopg.connect(**(admin | {"dbname": database})) as conn:
                assert conn.execute(
                    "SELECT version_num FROM alembic_version"
                ).fetchall() == [(head,)]
                if directory == "control-plane":
                    columns = conn.execute(
                        "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name='inbound_instances'"
                    ).fetchall()
                    assert {"runtime_status", "status", "order_id"} <= {
                        r[0] for r in columns
                    }
                    assert conn.execute(
                        "SELECT kind, device_limit FROM subscriptions ORDER BY kind"
                    ).fetchall() == [("family", 3), ("regular", 5)]
                    columns = {
                        row[0]
                        for row in conn.execute(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema='public' AND table_name='subscriptions'"
                        )
                    }
                    assert {
                        "device_limit_exceeded_at",
                        "replacement_subscription_id",
                        "replacement_retire_at",
                    } <= columns
                    assert conn.execute(
                        "SELECT count(*) FROM subscription_devices"
                    ).fetchone() == (0,)
                    assert conn.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema='public' AND table_name='subscriptions' "
                        "AND column_name='device_blocked_at'"
                    ).fetchone() == ("device_blocked_at",)
                    assert conn.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema='public' AND table_name='subscriptions' "
                        "AND column_name='device_limit'"
                    ).fetchone() == ("device_limit",)
                else:
                    assert conn.execute("SELECT count(*) FROM orders").fetchone() == (
                        0,
                    )
                    assert conn.execute(
                        "SELECT count(*) FROM promo_redemptions"
                    ).fetchone() == (0,)
                    columns = {
                        row[0]
                        for row in conn.execute(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema='public' AND table_name='subscriptions'"
                        )
                    }
                    assert {"device_limit", "legacy_pricing"} <= columns
                    assert conn.execute(
                        "SELECT device_limit, legacy_pricing FROM subscriptions"
                    ).fetchone() == (5, True)
                    assert conn.execute(
                        "SELECT to_regclass('public.subscription_reissues')"
                    ).fetchone() == ("subscription_reissues",)
                    assert conn.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema='public' AND table_name='notifications' "
                        "AND column_name='dedup_key'"
                    ).fetchone() == ("dedup_key",)
        finally:
            cluster.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                    sql.Identifier(database)
                )
            )
