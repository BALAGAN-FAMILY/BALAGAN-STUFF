"""Daily container PostgreSQL dumps with checked, restricted off-host transfer."""
# Commands and destinations come exclusively from root-owned configuration.
# ruff: noqa: S603, S607

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path


def run_backup(config):
    os.umask(0o077)
    directory = Path(config["directory"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    transferred = []
    for database in ("balagan", "balagan_billing"):
        filename = f"{database}-{stamp}.dump"
        target = directory / filename
        temporary = directory / (filename + ".partial")
        with temporary.open("wb") as stream:
            subprocess.run(
                [
                    "docker",
                    "exec",
                    config["container"],
                    "pg_dump",
                    "-U",
                    "postgres",
                    "-Fc",
                "-Z1",
                    database,
                ],
                stdout=stream,
                check=True,
            )
        with temporary.open("rb") as stream:
            subprocess.run(
                ["docker", "exec", "-i", config["container"], "pg_restore", "-l"],
                stdin=stream,
                stdout=subprocess.DEVNULL,
                check=True,
            )
        temporary.replace(target)
        with target.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        with target.open("rb") as stream:
            subprocess.run(
                [
                    "ssh",
                    "-i",
                    config["key"],
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "StrictHostKeyChecking=yes",
                    "-o",
                    "UserKnownHostsFile=" + config["known_hosts"],
                    "-o",
                    "ConnectTimeout=15",
                    config["destination"],
                    f"put {filename} {digest}",
                ],
                stdin=stream,
                check=True,
            )
        transferred.append(filename)
        # Only verified transfers allow pruning old local copies of this database.
        copies = sorted(directory.glob(database + "-*.dump"), reverse=True)
        for old in copies[config.get("local_keep", 3) :]:
            old.unlink()
    (directory / "last-success.json").write_text(
        json.dumps({"time": datetime.now(UTC).isoformat(), "files": transferred})
    )
    print(json.dumps({"backed_up": transferred}))


if __name__ == "__main__":
    run_backup(json.loads(Path("/etc/balagan-ops/backup.json").read_text()))
