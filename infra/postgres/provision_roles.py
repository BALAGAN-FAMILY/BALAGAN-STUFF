"""One-shot PostgreSQL privilege provisioning; private JSON arrives on stdin.

Run with the Core image's psycopg, never in the HTTP process. No customer rows
are read. Existing finance grants are deliberately left intact.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def validate(config: dict) -> None:
    names = []
    require(len(config["databases"]) == 2, "Expected Core and Billing databases")
    for spec in config["databases"]:
        for key in ("database", "runtime", "migrator"):
            value = spec[key]
            require(
                bool(re.fullmatch(r"[a-z][a-z0-9_]{2,62}", value)), "Invalid identifier"
            )
            require(
                value not in ("postgres", "public", "balagan_finance"), "Reserved name"
            )
            require(not value.startswith("pg_"), "Reserved PostgreSQL prefix")
            names.append(value)
        for key in ("runtime_password", "migrator_password"):
            require(len(spec[key]) >= 32, "Password too short")
    require(len(names) == len(set(names)), "Names must be distinct")


def execute(conn, template, *identifiers):
    return conn.execute(
        sql.SQL(template).format(*(sql.Identifier(i) for i in identifiers))
    )


def provision(config: dict) -> None:
    validate(config)
    admin = conninfo_to_dict(config["admin_dsn"])
    with psycopg.connect(make_conninfo(**(admin | {"dbname": "postgres"}))) as conn:
        conn.execute("SET LOCAL lock_timeout = '2s'")
        conn.execute("SET LOCAL statement_timeout = '30s'")
        for spec in config["databases"]:
            for role, password in (
                (spec["runtime"], spec["runtime_password"]),
                (spec["migrator"], spec["migrator_password"]),
            ):
                existing = conn.execute(
                    "SELECT oid, rolsuper, rolcreatedb, rolcreaterole, rolreplication, "
                    "rolbypassrls FROM pg_roles WHERE rolname = %s",
                    (role,),
                ).fetchone()
                if existing:
                    require(not any(existing[1:]), "Existing role is privileged")
                    require(
                        not conn.execute(
                            "SELECT 1 FROM pg_auth_members WHERE member=%s OR roleid=%s",
                            (existing[0], existing[0]),
                        ).fetchone(),
                        "Existing role has memberships",
                    )
                else:
                    execute(conn, "CREATE ROLE {}", role)
                conn.execute(
                    sql.SQL(
                        "ALTER ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )

    # Ownership changes are local to each database. REASSIGN OWNED would also
    # transfer postgres-owned shared objects, including unrelated databases.
    for spec in config["databases"]:
        database, runtime, migrator = (
            spec[k] for k in ("database", "runtime", "migrator")
        )
        with psycopg.connect(make_conninfo(**(admin | {"dbname": database}))) as conn:
            conn.execute("SET LOCAL lock_timeout = '2s'")
            conn.execute("SET LOCAL statement_timeout = '30s'")
            schemas = conn.execute(
                "SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' "
                "AND nspname <> 'information_schema'"
            ).fetchall()
            require(schemas == [("public",)], "Unexpected application schema")
            require(
                not conn.execute(
                    "SELECT 1 FROM pg_proc WHERE pronamespace='public'::regnamespace"
                ).fetchone(),
                "Review application functions before provisioning",
            )
            execute(conn, "ALTER DATABASE {} OWNER TO {}", database, migrator)
            execute(conn, "REVOKE ALL ON DATABASE {} FROM PUBLIC", database)
            execute(conn, "GRANT CONNECT ON DATABASE {} TO {}", database, runtime)
            for other in config["databases"]:
                if other is not spec:
                    execute(
                        conn,
                        "REVOKE ALL ON DATABASE {} FROM {}, {}",
                        database,
                        other["runtime"],
                        other["migrator"],
                    )
            execute(conn, "ALTER SCHEMA public OWNER TO {}", migrator)
            conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
            execute(conn, "GRANT USAGE ON SCHEMA public TO {}", runtime)
            # Precreate metadata so default table grants cannot let the HTTP
            # process forge migration history on a fresh installation.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS public.alembic_version "
                "(version_num varchar(32) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
            )
            objects = conn.execute(
                "SELECT c.relname,c.relkind,pg_get_userbyid(c.relowner) "
                "FROM pg_class c WHERE c.relnamespace='public'::regnamespace "
                "AND c.relkind IN ('r','p','S','v','m','f') "
                "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE "
                "d.classid='pg_class'::regclass AND d.objid=c.oid AND d.deptype='e') "
                "ORDER BY CASE WHEN c.relkind='S' THEN 1 ELSE 0 END,c.relname"
            ).fetchall()
            for name, kind, owner in objects:
                require(
                    owner in (admin.get("user", "postgres"), migrator),
                    "Unexpected owner",
                )
                obj = {
                    "S": "SEQUENCE",
                    "v": "VIEW",
                    "m": "MATERIALIZED VIEW",
                    "f": "FOREIGN TABLE",
                }.get(kind, "TABLE")
                execute(conn, f"ALTER {obj} public.{{}} OWNER TO {{}}", name, migrator)
                if kind == "S":
                    execute(
                        conn,
                        "REVOKE ALL ON SEQUENCE public.{} FROM PUBLIC, {}",
                        name,
                        runtime,
                    )
                    execute(
                        conn,
                        "GRANT USAGE, SELECT ON SEQUENCE public.{} TO {}",
                        name,
                        runtime,
                    )
                else:
                    execute(
                        conn,
                        "REVOKE ALL ON TABLE public.{} FROM PUBLIC, {}",
                        name,
                        runtime,
                    )
                    grants = (
                        "SELECT"
                        if name == "alembic_version" or kind in ("v", "m")
                        else "SELECT, INSERT, UPDATE, DELETE"
                    )
                    execute(
                        conn,
                        f"GRANT {grants} ON TABLE public.{{}} TO {{}}",
                        name,
                        runtime,
                    )
            execute(
                conn,
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
                "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}",
                migrator,
                runtime,
            )
            execute(
                conn,
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
                "GRANT USAGE, SELECT ON SEQUENCES TO {}",
                migrator,
                runtime,
            )
            execute(
                conn,
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} "
                "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC",
                migrator,
            )
    print("DATABASE_ROLES_PROVISIONED")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="Apply explicit privilege changes"
    )
    args = parser.parse_args()
    try:
        config = json.load(sys.stdin)
        validate(config)
        if args.apply:
            provision(config)
        else:
            print("VALIDATED; use --apply to provision")
    except (psycopg.Error, ValueError, KeyError, TypeError) as exc:
        # Driver exceptions can contain SQL, DSNs and passwords.
        print("Provisioning failed: " + type(exc).__name__, file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
