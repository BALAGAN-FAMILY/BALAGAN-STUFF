"""Изолированная проверка worker: prepare -> worker --once x2 -> reject -> worker --once -> verify.

DATABASE_URL передаётся через BALAGAN_CORE_DATABASE_URL, без печати credentials.
Допустимы только PostgreSQL БД rotation_rehearsal или rotation_rehearsal_*.
Требует отдельный rehearsal Core на той же тестовой БД и его HTTPS URL
в BALAGAN_ROTATION_REHEARSAL_CORE_URL. Production URL здесь запрещён.
Скрипт не вызывает approve и не выполняет SSH к source. Режим run вызывает
реальный worker и требует --execute; остальные режимы меняют только тестовую БД.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from control_plane import node_rotations as rotations
from control_plane.database import Base, create_database_engine, create_session_factory
from control_plane.models import Node, NodeRotation
from control_plane.rotation_infra import (
    InfrastructureBackend,
    InfrastructureError,
    RotationManifest,
)
from sqlalchemy import func, inspect, select
from sqlalchemy.engine import make_url


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument(
        "--mode", choices=["prepare", "reject", "verify", "run"], default="prepare"
    )
    parser.add_argument("--source", default="neth1")
    parser.add_argument("--database-env", default="BALAGAN_CORE_DATABASE_URL")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    database_url = os.environ[args.database_env]
    url = make_url(database_url)
    if url.get_backend_name() != "postgresql" or not (
        url.database == "rotation_rehearsal"
        or (url.database or "").startswith("rotation_rehearsal_")
    ):
        raise InfrastructureError("ISOLATED_REHEARSAL_DATABASE_REQUIRED")
    if args.mode == "run" and not args.execute:
        parser.error(
            "run requires --execute (creates and destroys a disposable cloud VPS)"
        )
    manifest = RotationManifest.load(args.manifest)
    rehearsal_url = os.environ.get("BALAGAN_ROTATION_REHEARSAL_CORE_URL", "").rstrip(
        "/"
    )
    if not rehearsal_url or rehearsal_url != manifest.ansible["vars"]["rotation_test"][
        "core_url"
    ].rstrip("/"):
        raise InfrastructureError("REHEARSAL_CORE_ENDPOINT_REQUIRED")
    source = manifest.sources[args.source]
    engine = create_database_engine(database_url)
    sessions = create_session_factory(engine)
    try:
        if args.mode in {"prepare", "run"}:
            # Never empty or drop a pre-existing database.
            if set(inspect(engine).get_table_names()) - {"alembic_version"}:
                raise InfrastructureError("EMPTY_REHEARSAL_DATABASE_REQUIRED")
            Base.metadata.create_all(engine)
            with sessions() as session:
                session.add(Node(id=source["node_id"], name=args.source))
                session.commit()
                operation = rotations.prepare_operation(session, args.source, 123)
                rotations.start_operation(session, operation.id)

        def worker_once():
            env = {
                **os.environ,
                "BALAGAN_CORE_DATABASE_URL": database_url,
                "BALAGAN_CORE_PUBLIC_URL": rehearsal_url,
            }
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "control_plane.rotation_runtime",
                    "--manifest",
                    str(args.manifest),
                    "--once",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode:
                raise InfrastructureError("REHEARSAL_WORKER_PROCESS_FAILED")

        if args.mode == "run":
            worker_once()
            worker_once()
        with sessions() as session:
            if session.scalar(select(func.count()).select_from(NodeRotation)) != 1:
                raise InfrastructureError("ONE_REHEARSAL_OPERATION_REQUIRED")
            operation = rotations.current_operation(session, args.source)
            if operation.approved_by or operation.switched_at:
                raise InfrastructureError("REHEARSAL_APPROVAL_FORBIDDEN")
            if args.mode in {"reject", "run"}:
                if operation.stage != "awaiting_test":
                    raise InfrastructureError("REHEARSAL_NOT_AWAITING_TEST")
                rotations.reject_operation(session, operation.id, 123)
        if args.mode == "run":
            worker_once()
        with sessions() as session:
            operation = rotations.current_operation(session, args.source)
            if args.mode in {"verify", "run"}:
                if (
                    operation.stage != "rejected"
                    or not operation.cleanup_completed_at
                    or operation.active_slot
                ):
                    raise InfrastructureError("REHEARSAL_CLEANUP_NOT_COMPLETE")
                backend = InfrastructureBackend(manifest)
                journal = backend.journal(operation.id)
                if not journal.data.get("destroyed") or not journal.data.get(
                    "test_secrets_removed"
                ):
                    raise InfrastructureError("REHEARSAL_RESOURCES_RETAINED")
                if backend.dns().lookup(journal.data["test_hostname"]) is not None:
                    raise InfrastructureError("REHEARSAL_DNS_RETAINED")
            print(
                json.dumps(
                    {
                        "operation_id": str(operation.id),
                        "stage": operation.stage,
                        "mode": args.mode,
                        "approved": False,
                        "switched": False,
                    }
                )
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - never print credential-bearing exceptions
        print(
            error.code
            if isinstance(error, InfrastructureError)
            else "REHEARSAL_FAILED",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
