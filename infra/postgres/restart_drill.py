"""Isolated PostgreSQL crash drill. Never targets existing containers or data."""

import argparse
import json
import re
import secrets
import subprocess
import time
from pathlib import Path


def run(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).strip()


def wait_ready(name, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = subprocess.run(
            ["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode == 0:
            return
        time.sleep(1)
    raise TimeoutError("Synthetic PostgreSQL did not become ready")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-disposable-drill", action="store_true", required=True
    )
    parser.add_argument("--compose", type=Path, required=True)
    args = parser.parse_args()
    compose = args.compose.read_text()
    section = compose.split("  postgres:\n", 1)[1].split("\n  core:", 1)[0]
    assert re.search(r"^    restart: unless-stopped$", section, re.MULTILINE)
    name = "balagan-a04-drill-" + secrets.token_hex(8)
    volume = name + "-data"
    created_volume = False
    created_container = False
    try:
        run("docker", "volume", "create", "--label", "balagan.synthetic=a04", volume)
        created_volume = True
        run(
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "--label",
            "balagan.synthetic=a04",
            "--network",
            "none",
            "--restart=unless-stopped",
            "--memory=384m",
            "-e",
            "POSTGRES_PASSWORD=" + secrets.token_urlsafe(32),
            "-v",
            volume + ":/var/lib/postgresql/data",
            "postgres:16",
        )
        created_container = True
        wait_ready(name)
        run(
            "docker",
            "exec",
            name,
            "psql",
            "-U",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            "CREATE TABLE recovery_marker (id integer PRIMARY KEY); INSERT INTO recovery_marker VALUES (42)",
        )
        # Docker restart policies only activate after a successful initial run.
        time.sleep(11)
        before = json.loads(run("docker", "inspect", name))[0]
        # Immediate shutdown skips a clean database shutdown, without a Docker
        # manual stop that would suppress the restart policy.
        run(
            "docker",
            "exec",
            "-u",
            "postgres",
            name,
            "pg_ctl",
            "-D",
            "/var/lib/postgresql/data",
            "stop",
            "-m",
            "immediate",
            "-W",
        )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            after = json.loads(run("docker", "inspect", name))[0]
            if after["RestartCount"] > before["RestartCount"]:
                break
            time.sleep(1)
        else:
            raise AssertionError("Docker did not restart synthetic PostgreSQL")
        wait_ready(name)
        value = run(
            "docker",
            "exec",
            name,
            "psql",
            "-U",
            "postgres",
            "-Atc",
            "SELECT id FROM recovery_marker",
        )
        assert value == "42"
        print(
            "A04_CRASH_RECOVERY_PASSED: automatic restart; synthetic committed row retained"
        )
    finally:
        if created_container:
            run("docker", "rm", "-f", name)
        if created_volume:
            run("docker", "volume", "rm", volume)


if __name__ == "__main__":
    main()
