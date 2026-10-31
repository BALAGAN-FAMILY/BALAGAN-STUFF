"""Restore the newest complete off-host backup pair in an isolated PostgreSQL.

The drill never connects to the production network or publishes a port.  It is
intentionally a host-side operations script: its configuration is root-owned
and it only needs Docker plus the backup receiver directory.
"""

# ruff: noqa: S603, S607

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DATABASES = ("balagan", "balagan_billing")
DUMP_PATTERN = re.compile(
    r"^(?P<database>balagan|balagan_billing)-(?P<stamp>\d{8}T\d{6}Z)\.dump$"
)
MINIMUM_FREE_BYTES = 6 * 1024**3
DEFAULT_TIMEOUT_SECONDS = 600


class DrillError(RuntimeError):
    """The backup pair cannot be safely restored and verified."""


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def load_latest_pair(directory: Path) -> tuple[str, dict[str, Path]]:
    """Return the newest timestamp for which both database dumps exist."""
    pairs: dict[str, dict[str, Path]] = {}
    for item in directory.iterdir():
        match = DUMP_PATTERN.fullmatch(item.name)
        if match and item.is_file() and item.stat().st_size > 0:
            pairs.setdefault(match["stamp"], {})[match["database"]] = item
    complete = [stamp for stamp, dumps in pairs.items() if set(dumps) == set(DATABASES)]
    if not complete:
        raise DrillError("No complete Core and Billing backup pair is available")
    stamp = max(complete)
    return stamp, pairs[stamp]


def required_free_bytes(dumps: dict[str, Path], configured_minimum: int) -> int:
    """Reserve room for expanded data and Docker's temporary restore files."""
    if configured_minimum < MINIMUM_FREE_BYTES:
        raise DrillError("Configured free-space threshold is below the safety minimum")
    expanded_size = sum(path.stat().st_size for path in dumps.values()) * 4
    return max(configured_minimum, expanded_size)


def require_pinned_postgres_image(image: str) -> None:
    if not re.fullmatch(r"postgres:16(?:\.\d+)?@sha256:[0-9a-f]{64}", image):
        raise DrillError("PostgreSQL image must be a postgres:16 immutable digest")


def docker_command(
    container: str,
    image: str,
    backup_directory: Path,
    work_directory: Path,
) -> list[str]:
    """Build a container command with no network and no published ports."""
    return [
        "docker",
        "run",
        "--detach",
        "--name",
        container,
        "--network",
        "none",
        "--pull",
        "never",
        "--security-opt",
        "no-new-privileges:true",
        "--mount",
        f"type=bind,src={work_directory},dst=/var/lib/postgresql/data",
        "--mount",
        f"type=bind,src={backup_directory},dst=/backups,readonly",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",  # noqa: S108 -- Docker tmpfs mount, not host path.
        "--env",
        "POSTGRES_HOST_AUTH_METHOD=trust",
        image,
    ]


def run(command: list[str], timeout: int, *, capture: bool = False) -> str:
    result = subprocess.run(
        command,
        check=True,
        text=True,
        timeout=timeout,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
    )
    return result.stdout.strip() if capture else ""


def wait_for_postgres(
    container: str, timeout: int, sleep: Callable[[float], None]
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = subprocess.run(
            ["docker", "exec", container, "pg_isready", "-U", "postgres"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode == 0:
            return
        sleep(1)
    raise DrillError("Timed out waiting for isolated PostgreSQL")


def public_table_count(container: str, database: str, timeout: int) -> int:
    output = run(
        [
            "docker",
            "exec",
            container,
            "psql",
            "-U",
            "postgres",
            "-d",
            database,
            "-Atc",
            "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname='public'",
        ],
        timeout,
        capture=True,
    )
    count = int(output)
    if count == 0:
        raise DrillError(f"Restored database {database} has no public tables")
    return count


def write_report(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def restore(
    config: dict[str, Any], *, sleep: Callable[[float], None] = time.sleep
) -> dict[str, Any]:
    backup_directory = Path(config["backup_directory"]).resolve(strict=True)
    state_directory = Path(config["state_directory"]).resolve()
    work_root = Path(config["work_directory"]).resolve()
    image = str(config["postgres_image"])
    timeout = int(config.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    minimum_free = int(config.get("minimum_free_bytes", MINIMUM_FREE_BYTES))
    if timeout < 60:
        raise DrillError("Restore timeout must be at least 60 seconds")
    require_pinned_postgres_image(image)
    stamp, dumps = load_latest_pair(backup_directory)
    required = required_free_bytes(dumps, minimum_free)
    free = shutil.disk_usage(work_root).free
    if free < required:
        raise DrillError(
            f"Insufficient disk space for restore drill: need {required}, have {free}"
        )

    container = "balagan-restore-drill-" + secrets.token_hex(8)
    run_directory = work_root / container
    started = time.monotonic()
    try:
        run_directory.mkdir(mode=0o700, parents=False)
        run(
            docker_command(container, image, backup_directory, run_directory), timeout
        )
        wait_for_postgres(container, timeout, sleep)
        tables: dict[str, int] = {}
        for database in DATABASES:
            run(
                ["docker", "exec", container, "createdb", "-U", "postgres", database],
                timeout,
            )
            run(
                [
                    "docker",
                    "exec",
                    container,
                    "pg_restore",
                    "--exit-on-error",
                    "--no-owner",
                    "--no-privileges",
                    "--dbname=" + database,
                    "/backups/" + dumps[database].name,
                ],
                timeout,
            )
            tables[database] = public_table_count(container, database, timeout)
        result = {
            "completed_at": utc_now(),
            "duration_seconds": round(time.monotonic() - started, 2),
            "image": image,
            "source_stamp": stamp,
            "files": {database: dumps[database].name for database in DATABASES},
            "public_table_counts": tables,
        }
        write_report(state_directory / "last-success.json", result)
        failure = state_directory / "last-failure.json"
        if failure.exists():
            failure.unlink()
        return result
    except Exception as error:
        write_report(
            state_directory / "last-failure.json",
            {"failed_at": utc_now(), "error_type": type(error).__name__},
        )
        raise
    finally:
        subprocess.run(
            ["docker", "rm", "--force", container],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        shutil.rmtree(run_directory, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", default="/etc/balagan-ops/restore-drill.json", type=Path
    )
    args = parser.parse_args()
    try:
        config = json.loads(args.config.read_text(encoding="utf-8"))
        print(json.dumps(restore(config), sort_keys=True))
    except Exception as error:
        print(f"Restore drill failed: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
