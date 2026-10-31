import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "restore_drill", Path(__file__).parents[1] / "ops" / "restore-drill.py"
)
restore_drill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore_drill)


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


def test_requires_pinned_postgres_16_image():
    restore_drill.require_pinned_postgres_image("postgres:16@sha256:" + "a" * 64)
    with pytest.raises(restore_drill.DrillError):
        restore_drill.require_pinned_postgres_image("postgres:16")


def test_container_has_no_network_or_published_ports(tmp_path):
    command = restore_drill.docker_command(
        "drill",
        "postgres:16@sha256:" + "a" * 64,
        tmp_path / "backups",
        tmp_path / "work",
    )

    assert command[command.index("--network") + 1] == "none"
    assert "-p" not in command
    assert "--publish" not in command
    mounts = [
        command[index + 1] for index, value in enumerate(command) if value == "--mount"
    ]
    assert any("dst=/backups,readonly" in mount for mount in mounts)


def test_restore_uses_postgres_role(tmp_path):
    dump = write_dump(tmp_path, "balagan", "20261031T030000Z")

    command = restore_drill.restore_command("drill", "balagan", dump)

    assert command[command.index("-U") + 1] == "postgres"
    assert command[-1] == "/backups/" + dump.name


def test_free_space_reserves_at_least_six_gib(tmp_path):
    dumps = {
        database: write_dump(tmp_path, database, "20261031T030000Z")
        for database in restore_drill.DATABASES
    }

    result = restore_drill.required_free_bytes(
        dumps, restore_drill.MINIMUM_FREE_BYTES
    )
    assert result == restore_drill.MINIMUM_FREE_BYTES
