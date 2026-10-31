# ruff: noqa: S108, S603, S607

import importlib.util
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "restore_drill", Path(__file__).parents[1] / "ops" / "restore-drill.py"
)
restore_drill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore_drill)

POSTGRES_IMAGE = (
    "postgres:16@sha256:"
    "1beaa3084eee2676f20a9cd9928f0bf2c5bf674f8e49f81017912183d377c61c"
)


def write_dump(directory: Path, database: str, stamp: str) -> Path:
    path = directory / f"{database}-{stamp}.dump"
    path.write_bytes(b"dump")
    return path


def test_uses_newest_complete_pair_and_ignores_newer_partial_dump(tmp_path):
    old = "20261030T030000Z"
    write_dump(tmp_path, "balagan", old)
    write_dump(tmp_path, "balagan_billing", old)
    write_dump(tmp_path, "balagan", "20261031T030000Z")

    stamp, dumps = restore_drill.load_latest_pair(tmp_path)

    assert stamp == old
    assert set(dumps) == {"balagan", "balagan_billing"}


def test_rejects_missing_complete_pair(tmp_path):
    write_dump(tmp_path, "balagan", "20261031T030000Z")

    with pytest.raises(restore_drill.DrillError, match="complete"):
        restore_drill.load_latest_pair(tmp_path)


def test_requires_pinned_restore_drill_image():
    image = "ghcr.io/balagan-family/balagan-restore-drill@sha256:" + "a" * 64
    restore_drill.require_pinned_image(image)
    with pytest.raises(restore_drill.DrillError):
        restore_drill.require_pinned_image("ghcr.io/balagan-family/balagan-restore-drill:main")


def test_systemd_container_has_no_socket_network_or_published_ports():
    service = (
        Path(__file__).parents[1] / "ops" / "balagan-restore-drill.service.j2"
    ).read_text(encoding="utf-8")

    assert "--network none" in service
    assert "--read-only" in service
    assert "docker.sock" not in service
    assert "--publish" not in service
    assert " -p " not in service


def test_restore_uses_postgres_role(tmp_path):
    dump = write_dump(tmp_path, "balagan", "20261031T030000Z")
    socket = tmp_path / "socket"

    command = restore_drill.restore_command("balagan", dump, socket)

    assert command[:2] == ["gosu", "postgres"]
    assert command[command.index("-U") + 1] == "postgres"
    assert command[-1] == str(dump)
    assert "docker" not in command


def test_free_space_reserves_at_least_six_gib(tmp_path):
    dumps = {
        database: write_dump(tmp_path, database, "20261031T030000Z")
        for database in restore_drill.DATABASES
    }

    result = restore_drill.required_free_bytes(
        dumps, restore_drill.MINIMUM_FREE_BYTES
    )
    assert result == restore_drill.MINIMUM_FREE_BYTES


@pytest.mark.skipif(
    os.name == "nt" and os.environ.get("BALAGAN_TEST_WINDOWS_DOCKER") != "1",
    reason="Docker bind mounts are verified on Linux CI",
)
def test_container_restores_pair_without_network_or_docker_socket(tmp_path):
    if not shutil.which("docker"):
        pytest.skip("Docker CLI is unavailable")
    if subprocess.run(["docker", "info"], capture_output=True).returncode:
        pytest.skip("Docker daemon is unavailable")

    image = "balagan-restore-drill:test-" + uuid.uuid4().hex
    source = "balagan-restore-source-" + uuid.uuid4().hex
    backup = tmp_path / "backups"
    state = tmp_path / "state"
    work = tmp_path / "work"
    for directory in (backup, state, work):
        directory.mkdir()
    work.chmod(0o777)
    ops_directory = Path(__file__).parents[1] / "ops"

    def run(args: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        return subprocess.run(args, check=True, text=True, **kwargs)

    try:
        run(
            [
                "docker",
                "build",
                "--file",
                str(ops_directory / "Dockerfile.restore-drill"),
                "--tag",
                image,
                str(ops_directory),
            ]
        )
        run(
            [
                "docker",
                "run",
                "--detach",
                "--rm",
                "--name",
                source,
                "--env",
                "POSTGRES_HOST_AUTH_METHOD=trust",
                POSTGRES_IMAGE,
            ],
            capture_output=True,
        )
        for _ in range(30):
            logs = subprocess.run(
                ["docker", "logs", source],
                capture_output=True,
            )
            ready = subprocess.run(
                [
                    "docker",
                    "exec",
                    source,
                    "psql",
                    "-U",
                    "postgres",
                    "-d",
                    "postgres",
                    "-Atc",
                    "SELECT 1",
                ],
                capture_output=True,
            )
            initialized = (
                b"PostgreSQL init process complete; ready for start up."
                in logs.stdout + logs.stderr
            )
            if initialized and ready.returncode == 0 and ready.stdout.strip() == b"1":
                break
            time.sleep(1)
        else:
            raise AssertionError("Synthetic PostgreSQL did not finish initialization")
        for database in restore_drill.DATABASES:
            run(["docker", "exec", source, "createdb", "-U", "postgres", database])
            run(
                [
                    "docker",
                    "exec",
                    source,
                    "psql",
                    "-U",
                    "postgres",
                    "-d",
                    database,
                    "-c",
                    "CREATE TABLE restore_probe (id integer PRIMARY KEY)",
                ]
            )
            filename = f"{database}-20261031T060000Z.dump"
            run(
                [
                    "docker",
                    "exec",
                    source,
                    "sh",
                    "-c",
                    f"pg_dump -U postgres -Fc {database} > /tmp/{filename}",
                ]
            )
            run(["docker", "cp", f"{source}:/tmp/{filename}", str(backup)])
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--cap-add",
                "CHOWN",
                "--cap-add",
                "DAC_OVERRIDE",
                "--cap-add",
                "SETGID",
                "--cap-add",
                "SETUID",
                "--security-opt",
                "no-new-privileges=true",
                "--mount",
                f"type=bind,src={backup},dst=/backups,readonly",
                "--mount",
                f"type=bind,src={state},dst=/state",
                "--mount",
                f"type=bind,src={work},dst=/work",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=64m",
                "--tmpfs",
                "/var/run/postgresql:rw,noexec,nosuid,size=16m",
                "--env",
                "PYTHONDONTWRITEBYTECODE=1",
                "--env",
                "BALAGAN_RESTORE_BACKUP_DIRECTORY=/backups",
                "--env",
                "BALAGAN_RESTORE_STATE_DIRECTORY=/state",
                "--env",
                "BALAGAN_RESTORE_WORK_DIRECTORY=/work",
                "--env",
                "BALAGAN_RESTORE_IMAGE_REFERENCE="
                "ghcr.io/balagan-family/balagan-restore-drill@sha256:"
                + "a" * 64,
                "--env",
                "BALAGAN_RESTORE_MINIMUM_FREE_BYTES=6442450944",
                "--env",
                "BALAGAN_RESTORE_TIMEOUT_SECONDS=600",
                image,
            ],
            text=True,
            capture_output=True,
        )
        if result.returncode:
            pytest.fail(
                "restore-drill container failed\n"
                f"stdout:\n{result.stdout}\n"
                f"stderr:\n{result.stderr}"
            )
        report = json.loads(result.stdout)
        assert report["public_table_counts"] == {"balagan": 1, "balagan_billing": 1}
        persisted_report = run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--cap-add",
                "DAC_OVERRIDE",
                "--security-opt",
                "no-new-privileges=true",
                "--mount",
                f"type=bind,src={state},dst=/state,readonly",
                "--entrypoint",
                "/bin/cat",
                image,
                "/state/last-success.json",
            ],
            capture_output=True,
        )
        assert json.loads(persisted_report.stdout) == report
        assert not list(work.iterdir())
    finally:
        subprocess.run(["docker", "rm", "--force", source], capture_output=True)
        subprocess.run(["docker", "image", "rm", image], capture_output=True)
