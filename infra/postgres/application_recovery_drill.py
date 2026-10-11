"""Opt-in isolated Core/Billing database-outage drill, not a host reboot test."""

import argparse
import base64
import json
import os
import secrets
import subprocess
import time
from pathlib import Path


def run(*args, data=None):
    return subprocess.check_output(
        args, input=data, text=True, stderr=subprocess.STDOUT, timeout=180
    ).strip()


def inspect(name):
    return json.loads(run("docker", "inspect", name))[0]


def wait_for(check, description, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            return check()
        except (subprocess.CalledProcessError, AssertionError):
            time.sleep(1)
    raise TimeoutError(description)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-disposable-drill", action="store_true", required=True
    )
    parser.add_argument("--test-image", required=True)
    parser.add_argument(
        "--keep-for-reboot",
        help="Private new state path; preserves synthetic fixtures, does not reboot",
    )
    args = parser.parse_args()
    prefix = "balagan-a04-app-drill-" + secrets.token_hex(8)
    network, volume = prefix + "-net", prefix + "-data"
    pg, core, billing = prefix + "-pg", prefix + "-core", prefix + "-billing"
    containers = []
    made_network = made_volume = False
    keep_resources = False
    password = secrets.token_urlsafe(32)
    key = secrets.token_urlsafe(32)
    dsn = f"postgresql+psycopg://postgres:{password}@{pg}/"
    core_env = {
        "BALAGAN_CORE_DATABASE_URL": dsn + "core_test?connect_timeout=3",
        "BALAGAN_CORE_ADMIN_API_KEY": key,
        "BALAGAN_CORE_CLIENT_CONFIG_FERNET_KEY": base64.urlsafe_b64encode(
            secrets.token_bytes(32)
        ).decode(),
        "BALAGAN_CORE_PUBLIC_URL": "https://core.invalid",
    }
    billing_env = {
        "BALAGAN_BILLING_DATABASE_URL": dsn + "billing_test?connect_timeout=3",
        "BALAGAN_BILLING_APP_ENV": "test",
        "BALAGAN_BILLING_PROVIDER": "test",
        "BALAGAN_BILLING_SERVICE_API_KEY": key,
        "BALAGAN_BILLING_TEST_SIGNING_KEY": key,
        "BALAGAN_BILLING_CORE_ADMIN_KEY": key,
        "BALAGAN_BILLING_CORE_URL": f"http://{core}:8080",
    }

    def python_container(name, env, package, code=None):
        command = ["docker", "run", "--network", network, "--memory=192m", "--cpus=0.5"]
        if code is None:
            command += ["-d", "--name", name, "--restart=unless-stopped"]
        else:
            command += ["--rm"]
        command += [
            "--label",
            "balagan.synthetic=a04",
            "--entrypoint",
            "python",
            "-e",
            f"PYTHONPATH=/work/core/{package}/src",
        ]
        for field, value in env.items():
            command += ["-e", field + "=" + value]
        command += [args.test_image]
        if code is not None:
            command += ["-c", code]
        else:
            module, port = (
                ("control_plane", "8080")
                if package == "control-plane"
                else ("billing", "8090")
            )
            command += [
                "-m",
                "uvicorn",
                module + ".main:app",
                "--host",
                "0.0.0.0",
                "--port",
                port,
            ]
        output = run(*command)
        if code is None:
            containers.append(name)
        return output

    def request(app, path, expected=200, body=None):
        name, port, header = (
            (core, 8080, "X-Admin-Key")
            if app == "core"
            else (billing, 8090, "X-Service-Key")
        )
        # Only synthetic endpoints and credentials, no production network access.
        code = (
            (
                "import json,urllib.request,urllib.error; "
                f"r=urllib.request.Request('http://127.0.0.1:{port}{path}',"
                f"headers={{{header!r}:{key!r},'Content-Type':'application/json'}},"
                f"data={json.dumps(body).encode()!r}"
                if body is not None
                else "import json,urllib.request,urllib.error; "
                f"r=urllib.request.Request('http://127.0.0.1:{port}{path}',headers={{{header!r}:{key!r}}}"
            )
            + ");\ntry:\n s=urllib.request.urlopen(r,timeout=8); status=s.status; data=s.read()\nexcept urllib.error.HTTPError as e:\n status=e.code; data=e.read()\n"
        )
        code += f"assert status == {expected}, status\nprint(data.decode() if status == 200 or status == 201 else status)"
        return run("docker", "exec", name, "python", "-c", code)

    def ready():
        # The entrypoint's temporary init server accepts Unix sockets only.
        run("docker", "exec", pg, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")

    try:
        run(
            "docker",
            "network",
            "create",
            "--internal",
            "--label",
            "balagan.synthetic=a04",
            network,
        )
        made_network = True
        run("docker", "volume", "create", "--label", "balagan.synthetic=a04", volume)
        made_volume = True
        run(
            "docker",
            "run",
            "-d",
            "--name",
            pg,
            "--network",
            network,
            "--memory=384m",
            "--cpus=0.5",
            "--restart=unless-stopped",
            "--label",
            "balagan.synthetic=a04",
            "-v",
            volume + ":/var/lib/postgresql/data",
            "-e",
            "POSTGRES_PASSWORD=" + password,
            "postgres:16",
        )
        containers.append(pg)
        wait_for(ready, "synthetic database readiness")
        for db in ("core_test", "billing_test"):
            run("docker", "exec", pg, "createdb", "-U", "postgres", db)
        # Disposable synthetic schemas only; no real backups, migrations or keys.
        for env, package, module in (
            (core_env, "control-plane", "control_plane"),
            (billing_env, "billing", "billing"),
        ):
            code = f"from {module}.database import Base,create_database_engine; import {module}.models; import os; Base.metadata.create_all(create_database_engine(os.environ[{('BALAGAN_CORE_DATABASE_URL' if module == 'control_plane' else 'BALAGAN_BILLING_DATABASE_URL')!r}]))"
            python_container("", env, package, code)
        python_container(core, core_env, "control-plane")
        python_container(billing, billing_env, "billing")
        wait_for(lambda: request("core", "/health"), "Core liveness")
        wait_for(
            lambda: request("billing", "/api/v1/plans"), "Billing database readiness"
        )
        subscription = json.loads(
            request("core", "/api/v1/users", 201, {"telegram_id": 12345})
        )
        request("billing", "/api/v1/customers", 200, {"telegram_id": 12345})
        sub_id = subscription["subscription_id"]

        def business_ready():
            request("core", f"/api/v1/subscriptions/{sub_id}")
            request("billing", "/api/v1/customers/12345")

        business_ready()
        baseline = {n: inspect(n) for n in (pg, core, billing)}
        # A sustained outage ensures real pooled connections break, not just a
        # green liveness endpoint while the application cannot access its DB.
        run("docker", "stop", "--time=5", pg)
        request("core", f"/api/v1/subscriptions/{sub_id}", 500)
        request("billing", "/api/v1/customers/12345", 500)
        run("docker", "start", pg)
        wait_for(ready, "database after outage")
        wait_for(business_ready, "business APIs after database outage")
        print("A04_APPLICATION_OUTAGE_RECOVERY_PASSED", flush=True)

        time.sleep(11)
        old_count = inspect(pg)["RestartCount"]
        run(
            "docker",
            "exec",
            "-u",
            "postgres",
            pg,
            "pg_ctl",
            "-D",
            "/var/lib/postgresql/data",
            "stop",
            "-m",
            "immediate",
            "-W",
        )

        def restarted():
            assert inspect(pg)["RestartCount"] > old_count

        wait_for(restarted, "automatic database restart")
        wait_for(ready, "database after crash")
        wait_for(business_ready, "business APIs after database crash")
        for name in (core, billing):
            after = inspect(name)
            assert after["Id"] == baseline[name]["Id"]
            assert after["State"]["StartedAt"] == baseline[name]["State"]["StartedAt"]
            assert after["RestartCount"] == baseline[name]["RestartCount"]
        print(
            "A04_APPLICATION_CRASH_RECOVERY_PASSED: same app processes; synthetic records readable",
            flush=True,
        )
        # Exercise unordered cold startup separately. This is not an OS reboot:
        # the existing Docker daemon and unrelated services remain untouched.
        run("docker", "stop", "--time=5", core, billing, pg)
        billing_restarts = inspect(billing)["RestartCount"]
        run("docker", "start", core, billing)

        def billing_retried_startup():
            assert inspect(billing)["RestartCount"] > billing_restarts

        wait_for(
            billing_retried_startup, "Billing retry while database absent", timeout=45
        )
        run("docker", "start", pg)
        wait_for(ready, "database after unordered startup")
        wait_for(business_ready, "business APIs after unordered startup")
        print(
            "A04_UNORDERED_STARTUP_RECOVERY_PASSED: no manual app restart after DB became ready",
            flush=True,
        )
        if args.keep_for_reboot:
            state = {
                "prefix": prefix,
                "network": network,
                "volume": volume,
                "pg": pg,
                "core": core,
                "billing": billing,
                "synthetic_api_key": key,
                "subscription_id": sub_id,
                "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                "containers": {
                    name: {
                        "id": inspect(name)["Id"],
                        "started": inspect(name)["State"]["StartedAt"],
                    }
                    for name in containers
                },
            }
            descriptor = os.open(
                args.keep_for_reboot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            with os.fdopen(descriptor, "w") as output:
                json.dump(state, output)
            keep_resources = True
            print("A04_SYNTHETIC_REBOOT_FIXTURE_READY", flush=True)
    finally:
        for name in reversed(containers) if not keep_resources else []:
            run("docker", "rm", "-f", name)
        if made_volume and not keep_resources:
            run("docker", "volume", "rm", volume)
        if made_network and not keep_resources:
            run("docker", "network", "rm", network)


if __name__ == "__main__":
    main()
