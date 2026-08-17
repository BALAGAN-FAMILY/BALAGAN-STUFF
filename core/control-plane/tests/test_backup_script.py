from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "ops" / "balagan-core-backup.sh"
HEALTHCHECK_SCRIPT = (
    Path(__file__).parents[1] / "ops" / "balagan-core-healthcheck.sh"
)
BASH = shutil.which("bash")
assert BASH is not None


def _executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


def test_backup_is_verified_and_published_atomically(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    backup_dir = tmp_path / "backups"
    bin_dir.mkdir()
    _executable(
        bin_dir / "pg_dump",
        "#!/bin/sh\n"
        "for arg in \"$@\"; do\n"
        "  case \"$arg\" in --file=*) out=${arg#--file=};; esac\n"
        "done\n"
        "printf 'custom-format-fixture' >\"$out\"\n",
    )
    _executable(
        bin_dir / "pg_restore",
        "#!/bin/sh\ntest \"$1\" = --list && test -s \"$2\"\n",
    )
    _executable(
        bin_dir / "sha256sum",
        "#!/bin/sh\nprintf 'fixture-sha256  %s\\n' \"$1\"\n",
    )

    env = os.environ | {
        "BALAGAN_BACKUP_DIR": str(backup_dir),
        "BALAGAN_DATABASE_NAME": "balagan_test",
        "PG_DUMP_BIN": str(bin_dir / "pg_dump"),
        "PG_RESTORE_BIN": str(bin_dir / "pg_restore"),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
    }
    result = subprocess.run(  # noqa: S603
        [BASH, str(SCRIPT)], env=env, text=True, capture_output=True, check=True
    )

    dumps = list(backup_dir.glob("balagan_test-*.dump"))
    checksums = list(backup_dir.glob("balagan_test-*.dump.sha256"))
    assert len(dumps) == 1
    assert len(checksums) == 1
    assert not list(backup_dir.glob(".*.dump"))
    assert "Created verified PostgreSQL backup" in result.stdout


def test_backup_rejects_broad_destination() -> None:
    result = subprocess.run(  # noqa: S603
        [BASH, str(SCRIPT)],
        env=os.environ | {"BALAGAN_BACKUP_DIR": "/var/backups"},
        text=True,
        capture_output=True,
    )

    assert result.returncode == 2
    assert "too broad" in result.stderr


def test_core_healthcheck_has_valid_shell_syntax() -> None:
    subprocess.run(  # noqa: S603
        [BASH, "-n", str(HEALTHCHECK_SCRIPT)], check=True
    )
    source = HEALTHCHECK_SCRIPT.read_text(encoding="utf-8")
    assert "pg_isready" in source
    assert "balagan-core nginx postgresql" in source
    assert "BALAGAN_BACKUP_MAX_AGE_MINUTES" in source
