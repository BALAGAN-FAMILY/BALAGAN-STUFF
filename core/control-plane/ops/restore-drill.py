"""Restore the newest off-host backup pair inside this disposable container."""

# ruff: noqa: S603, S607

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DATABASES = ("balagan", "balagan_billing")
DUMP_PATTERN = re.compile(
    r"^(?P<database>balagan|balagan_billing)-(?P<stamp>\d{8}T\d{6}Z)\.dump$"
)
IMAGE_PATTERN = re.compile(
    r"^ghcr\.io/balagan-family/balagan-restore-drill@sha256:[0-9a-f]{64}$"
)
MINIMUM_FREE_BYTES = 6 * 1024**3
DEFAULT_TIMEOUT_SECONDS = 600


class DrillError(RuntimeError):
    """The selected backup pair cannot be restored safely."""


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
    if configured_minimum < MINIMUM_FREE_BYTES:
        raise DrillError("Configured free-space threshold is below the safety minimum")
    expanded_size = sum(path.stat().st_size for path in dumps.values()) * 4
    return max(configured_minimum, expanded_size)


def require_pinned_image(image: str) -> None:
    if not IMAGE_PATTERN.fullmatch(image):
        raise DrillError("Restore drill image must be an immutable GHCR digest")


def command(args: list[str], timeout: int, *, capture: bool = False) -> str:
    try:
        result = subprocess.run(
            args,
            check=True,
            text=True,
            timeout=timeout,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    except subprocess.CalledProcessError as error:
        executable = args[2] if args[:2] == ["gosu", "postgres"] else args[0]
        detail = (error.stderr or "").strip().splitlines()
        suffix = f": {detail[-1]}" if detail else ""
        raise DrillError(f"Database command failed: {executable}{suffix}") from error
    return result.stdout.strip() if capture else ""


def postgres_command(args: list[str]) -> list[str]:
    return ["gosu", "postgres", *args]


def restore_command(database: str, dump: Path, socket_directory: Path) -> list[str]:
    return postgres_command(
        [
            "pg_restore",
            "--exit-on-error",
            "--no-owner",
            "--no-privileges",
            "-h",
            str(socket_directory),
            "-U",
            "postgres",
            "--dbname=" + database,
            str(dump),
        ]
    )


def public_table_count(database: str, socket_directory: Path, timeout: int) -> int:
    output = command(
        postgres_command(
            [
                "psql",
                "-h",
                str(socket_directory),
                "-U",
                "postgres",
                "-d",
                database,
                "-Atc",
                "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname='public'",
            ]
        ),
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


def required_path(name: str) -> Path:
    value = os.environ.get(name)
    if not value:
        raise DrillError(f"Missing required runtime setting: {name}")
    return Path(value).resolve()


def restore() -> dict[str, Any]:
    backup_directory = required_path("BALAGAN_RESTORE_BACKUP_DIRECTORY")
    state_directory = required_path("BALAGAN_RESTORE_STATE_DIRECTORY")
    work_root = required_path("BALAGAN_RESTORE_WORK_DIRECTORY")
    image = os.environ.get("BALAGAN_RESTORE_IMAGE_REFERENCE", "")
    timeout = int(
        os.environ.get("BALAGAN_RESTORE_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)
    )
    minimum_free = int(
        os.environ.get("BALAGAN_RESTORE_MINIMUM_FREE_BYTES", MINIMUM_FREE_BYTES)
    )
    if timeout < 60:
        raise DrillError("Restore timeout must be at least 60 seconds")
    require_pinned_image(image)
    stamp, dumps = load_latest_pair(backup_directory)
    required = required_free_bytes(dumps, minimum_free)
    free = shutil.disk_usage(work_root).free
    if free < required:
        raise DrillError(
            f"Insufficient disk space for restore drill: need {required}, have {free}"
        )

    import pwd

    postgres = pwd.getpwnam("postgres")
    run_directory = work_root / ("run-" + secrets.token_hex(8))
    input_directory = run_directory / "input"
    data_directory = run_directory / "data"
    socket_directory = run_directory / "socket"
    started = time.monotonic()
    postgres_started = False
    try:
        for directory in (
            run_directory,
            data_directory,
            socket_directory,
        ):
            directory.mkdir(mode=0o700, parents=True, exist_ok=False)
            os.chown(directory, postgres.pw_uid, postgres.pw_gid)
        input_directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        staged_dumps: dict[str, Path] = {}
        for database, dump in dumps.items():
            staged_dump = input_directory / dump.name
            shutil.copyfile(dump, staged_dump)
            os.chmod(staged_dump, 0o644)
            staged_dumps[database] = staged_dump
        os.chown(input_directory, postgres.pw_uid, postgres.pw_gid)
        command(
            postgres_command(
                [
                    "initdb",
                    "-D",
                    str(data_directory),
                    "--auth-local=trust",
                    "--auth-host=reject",
                ]
            ),
            timeout,
        )
        command(
            postgres_command(
                [
                    "pg_ctl",
                    "-D",
                    str(data_directory),
                    "-o",
                    "-c listen_addresses='' -c unix_socket_directories='"
                    + str(socket_directory)
                    + "'",
                    "-w",
                    "start",
                ]
            ),
            timeout,
        )
        postgres_started = True
        tables: dict[str, int] = {}
        for database in DATABASES:
            command(
                postgres_command(
                    [
                        "createdb",
                        "-h",
                        str(socket_directory),
                        "-U",
                        "postgres",
                        database,
                    ]
                ),
                timeout,
            )
            command(
                restore_command(database, staged_dumps[database], socket_directory),
                timeout,
            )
            tables[database] = public_table_count(database, socket_directory, timeout)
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
        if postgres_started:
            subprocess.run(
                postgres_command(
                    ["pg_ctl", "-D", str(data_directory), "-m", "fast", "-w", "stop"]
                ),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        shutil.rmtree(run_directory, ignore_errors=True)


def main() -> int:
    try:
        print(json.dumps(restore(), sort_keys=True))
    except Exception as error:
        print(f"Restore drill failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
