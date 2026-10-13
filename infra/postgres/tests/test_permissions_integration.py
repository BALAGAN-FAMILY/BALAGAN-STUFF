"""Use A03_TEST_ADMIN_DSN only against a disposable PostgreSQL 16 cluster."""

import importlib.util
import os
import secrets
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

spec = importlib.util.spec_from_file_location(
    "provision_roles", Path(__file__).parents[1] / "provision_roles.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def forbidden(conn, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
        conn.execute(statement)


@pytest.mark.skipif(
    not os.environ.get("A03_TEST_ADMIN_DSN"),
    reason="Disposable PostgreSQL DSN required",
)
def test_role_permissions_and_existing_finance_grants():
    admin = conninfo_to_dict(os.environ["A03_TEST_ADMIN_DSN"])
    prefix = "t_a03_" + secrets.token_hex(5)
    finance = prefix + "_finance"
    config = {
        "admin_dsn": os.environ["A03_TEST_ADMIN_DSN"],
        "databases": [
            {
                "database": prefix + "_" + app,
                "runtime": prefix + "_" + app + "_run",
                "migrator": prefix + "_" + app + "_mig",
                "runtime_password": secrets.token_urlsafe(32),
                "migrator_password": secrets.token_urlsafe(32),
            }
            for app in ("core", "bill")
        ],
    }
    created = []
    roles = []
    with psycopg.connect(
        **(admin | {"dbname": "postgres"}), autocommit=True
    ) as cluster:
        try:
            cluster.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(finance),
                    sql.Literal("synthetic-finance-test-password"),
                )
            )
            roles.append(finance)
            for item in config["databases"]:
                cluster.execute(
                    sql.SQL("CREATE DATABASE {}").format(
                        sql.Identifier(item["database"])
                    )
                )
                created.append(item["database"])
                with psycopg.connect(**(admin | {"dbname": item["database"]})) as conn:
                    conn.execute(
                        "CREATE TABLE fixture (id bigserial PRIMARY KEY, amount bigint)"
                    )
                    conn.execute(
                        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                            sql.Identifier(item["database"]), sql.Identifier(finance)
                        )
                    )
                    conn.execute(
                        sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(
                            sql.Identifier(finance)
                        )
                    )
                    conn.execute(
                        sql.SQL("GRANT SELECT(amount) ON fixture TO {}").format(
                            sql.Identifier(finance)
                        )
                    )
                roles.extend([item["runtime"], item["migrator"]])
            module.provision(config)
            module.provision(config)
            for item in config["databases"]:
                db = admin | {"dbname": item["database"]}
                with psycopg.connect(
                    **(
                        db
                        | {
                            "user": item["migrator"],
                            "password": item["migrator_password"],
                        }
                    ),
                    autocommit=True,
                ) as conn:
                    conn.execute(
                        "CREATE TABLE future_fixture (id bigserial PRIMARY KEY, amount bigint)"
                    )
                    conn.execute("ALTER TABLE future_fixture ADD COLUMN note text")
                runtime = db | {
                    "user": item["runtime"],
                    "password": item["runtime_password"],
                }
                with psycopg.connect(**runtime, autocommit=True) as conn:
                    for table in ("fixture", "future_fixture"):
                        conn.execute(
                            sql.SQL("INSERT INTO {}(amount) VALUES (4)").format(
                                sql.Identifier(table)
                            )
                        )
                        conn.execute(
                            sql.SQL("UPDATE {} SET amount=5").format(
                                sql.Identifier(table)
                            )
                        )
                        assert conn.execute(
                            sql.SQL("SELECT amount FROM {}").format(
                                sql.Identifier(table)
                            )
                        ).fetchall() == [(5,)]
                        conn.execute(
                            sql.SQL("DELETE FROM {}").format(sql.Identifier(table))
                        )
                    conn.execute("SELECT version_num FROM alembic_version")
                    for statement in [
                        "CREATE TABLE public.forbidden(id int)",
                        "CREATE TEMP TABLE forbidden(id int)",
                        "ALTER TABLE fixture ADD COLUMN forbidden int",
                        "DROP TABLE fixture",
                        "TRUNCATE fixture",
                        "INSERT INTO alembic_version VALUES ('forged')",
                        "SET ROLE " + item["migrator"],
                    ]:
                        forbidden(conn, statement)
                other = next(s for s in config["databases"] if s is not item)
                for role in ("runtime", "migrator"):
                    with pytest.raises(psycopg.OperationalError):
                        psycopg.connect(
                            **(
                                db
                                | {
                                    "dbname": other["database"],
                                    "user": item[role],
                                    "password": item[role + "_password"],
                                }
                            )
                        )
                with psycopg.connect(
                    **(
                        db
                        | {
                            "user": finance,
                            "password": "synthetic-finance-test-password",
                        }
                    ),
                    autocommit=True,
                ) as conn:
                    conn.execute("SELECT amount FROM fixture")
                    forbidden(conn, "INSERT INTO fixture(amount) VALUES (1)")
        finally:
            for database in reversed(created):
                cluster.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(database)
                    )
                )
            for role in reversed(roles):
                cluster.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                )
