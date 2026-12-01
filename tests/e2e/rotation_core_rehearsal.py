"""Isolated Core for an actual candidate VPS; never uses production credentials.

Run on the disposable candidate after Docker/Nginx have been installed. The Core
listener and its mTLS ingress are loopback-only. Ansible supplies the generated
enrollment token and CA to the candidate's test Node Agent.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import subprocess
import time
import urllib.request
from pathlib import Path


def command(*args: str, stdin: str | None = None) -> str:
    result = subprocess.run(args, input=stdin, text=True, capture_output=True, timeout=240)
    if result.returncode:
        raise RuntimeError(f"rehearsal command failed: {args[0]}")
    return result.stdout.strip()


def private(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)


def api(state: Path, path: str, payload: dict | None = None) -> dict:
    request = urllib.request.Request(
        "http://127.0.0.1:28080" + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={
            "X-Admin-Key": (state / "admin-key").read_text().strip(),
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def prepare(state: Path, image: str, node_name: str) -> None:
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    config = state / "config"
    config.mkdir(mode=0o755, exist_ok=True)
    database = state / "database"
    database.mkdir(mode=0o700, exist_ok=True)
    if not (state / "admin-key").exists():
        private(state / "admin-key", secrets.token_urlsafe(40))
    if not (config / "ca.key").exists():
        command("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                "-keyout", str(config / "ca.key"), "-out", str(config / "ca.pem"),
                "-days", "2", "-subj", "/CN=Disposable rotation rehearsal CA")
        command("openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes",
                "-keyout", str(config / "server.key"), "-out", str(config / "server.csr"),
                "-subj", "/CN=rotation-core.invalid")
        (config / "server.ext").write_text(
            "subjectAltName=DNS:rotation-core.invalid\nextendedKeyUsage=serverAuth\n"
        )
        command("openssl", "x509", "-req", "-in", str(config / "server.csr"),
                "-CA", str(config / "ca.pem"), "-CAkey", str(config / "ca.key"),
                "-CAcreateserial", "-out", str(config / "server.pem"), "-days", "2",
                "-extfile", str(config / "server.ext"))
    for name in ("ca.key", "ca.pem"):
        os.chown(config / name, 10001, 10001)
        (config / name).chmod(0o600 if name.endswith("key") else 0o644)
    (config / "server.key").chmod(0o600)
    os.chown(database, 10001, 10001)
    if not (state / "core.env").exists():
        private(state / "core.env", "\n".join([
            "BALAGAN_CORE_DATABASE_URL=sqlite+pysqlite:////state/core.sqlite3",
            "BALAGAN_CORE_PUBLIC_URL=https://rotation-core.invalid:18443",
            "BALAGAN_CORE_CLIENT_CONFIG_FERNET_KEY=" + base64.urlsafe_b64encode(os.urandom(32)).decode(),
            "BALAGAN_CORE_ADMIN_API_KEY=" + (state / "admin-key").read_text(),
            "BALAGAN_CORE_CA_CERTIFICATE_PATH=/rehearsal/ca.pem",
            "BALAGAN_CORE_CA_PRIVATE_KEY_PATH=/rehearsal/ca.key",
        ]) + "\n")
    # The fixed name and loopback bindings prevent accidentally joining the live stack.
    exists = subprocess.run(["docker", "inspect", "balagan-rotation-test-core"],
                            capture_output=True).returncode == 0
    if not exists:
        command("docker", "run", "-d", "--name", "balagan-rotation-test-core",
                "--restart", "unless-stopped", "--memory", "256m",
                "--env-file", str(state / "core.env"),
                "-v", f"{database}:/state", "-v", f"{config}:/rehearsal:ro",
                "-p", "127.0.0.1:28080:8080", image, "sh", "-c",
                "python -c 'from control_plane.config import get_settings; "
                "from control_plane.database import Base,create_database_engine; "
                "import control_plane.models; Base.metadata.create_all("
                "create_database_engine(get_settings().database_url))' && "
                "exec uvicorn control_plane.main:app --host 0.0.0.0 --port 8080 --no-access-log")
    for _ in range(60):
        try:
            api(state, "/health")
            break
        except (OSError, ValueError):
            time.sleep(1)
    else:
        raise RuntimeError("isolated Core did not become healthy")
    ingress = f"""map $ssl_client_s_dn $rotation_test_node_id {{
    default "";
    "~^CN=(?<rotation_test_cn>[1-9][0-9]*)(?:,|$)" $rotation_test_cn;
}}
map $http_upgrade $rotation_test_upgrade {{ default upgrade; "" close; }}
server {{
    listen 127.0.0.1:18443 ssl;
    server_name rotation-core.invalid;
    ssl_certificate {config}/server.pem;
    ssl_certificate_key {config}/server.key;
    ssl_client_certificate {config}/ca.pem;
    ssl_verify_client optional;
    location ~ ^/control/v1/(stream|certificate/rotate|nodes/) {{
        if ($ssl_client_verify != SUCCESS) {{ return 403; }}
        if ($rotation_test_node_id = "") {{ return 403; }}
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $rotation_test_upgrade;
        proxy_set_header X-Balagan-Node-Id $rotation_test_node_id;
        proxy_read_timeout 90s;
        proxy_pass http://127.0.0.1:28080;
    }}
    location / {{
        proxy_set_header X-Balagan-Node-Id "";
        proxy_pass http://127.0.0.1:28080;
    }}
}}
"""
    Path("/etc/nginx/conf.d/balagan-rotation-test-core.conf").write_text(ingress)
    hosts = Path("/etc/hosts")
    if "rotation-core.invalid" not in hosts.read_text():
        with hosts.open("a") as stream:
            stream.write("\n127.0.0.1 rotation-core.invalid\n")
    command("nginx", "-t")
    command("systemctl", "reload", "nginx")
    name_file = state / "enrollment-node-name"
    if not (state / "enrollment.token").exists() or not name_file.exists() or name_file.read_text() != node_name:
        token = api(state, "/api/v1/enrollment-tokens", {
            "name": node_name, "pool": "rotation-test", "ttl_seconds": 86400,
        })
        private(state / "enrollment.token", token["token"])
        private(name_file, node_name)
    print(json.dumps({"core_url": "https://rotation-core.invalid:18443",
                      "token_file": str(state / "enrollment.token"),
                      "ca_file": str(config / "ca.pem"), "healthy": True}))


def verify(state: Path) -> None:
    script = """import json
from sqlalchemy import select
from control_plane.config import get_settings
from control_plane.database import create_database_engine,create_session_factory
from control_plane.models import Node,InboundInstance,UserAssignment,ClientConfig
factory=create_session_factory(create_database_engine(get_settings().database_url))
with factory() as session:
    nodes=session.scalars(select(Node)).all()
    inbounds=session.scalars(select(InboundInstance)).all()
    assignments=session.scalars(select(UserAssignment)).all()
    configs=session.scalars(select(ClientConfig)).all()
    print(json.dumps({'connected':sum(n.connected for n in nodes),
        'ready':sum(i.runtime_status=='ready' for i in inbounds),
        'assignments':len(assignments),
        'applied':sum(a.actual_status == 'active' for a in assignments),
        'published_configs':sum(c.published for c in configs)}))
"""
    for _ in range(90):
        result = json.loads(command("docker", "exec", "-i", "balagan-rotation-test-core",
                                    "python", "-", stdin=script))
        if result["connected"] and result["ready"] >= 2:
            break
        time.sleep(1)
    else:
        raise RuntimeError("test Node Agent did not establish its mTLS WSS connection")
    if not (state / "user-id").exists():
        user = api(state, "/api/v1/users", {"access_tier": "regions"})
        private(state / "user-id", str(user["subscription_id"]))
    for _ in range(90):
        result = json.loads(command("docker", "exec", "-i", "balagan-rotation-test-core",
                                    "python", "-", stdin=script))
        if result["applied"] >= 2 and result["published_configs"] >= 2:
            print(json.dumps(result))
            return
        time.sleep(1)
    raise RuntimeError("test Core did not provision the synthetic client in both inbounds")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "verify"])
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--image", default="balagan-core:rotation-drill")
    parser.add_argument("--node-name", default="rotation-test")
    parser.add_argument("--confirm-disposable-candidate", action="store_true", required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.state.resolve(), args.image, args.node_name)
    else:
        verify(args.state.resolve())


if __name__ == "__main__":
    main()
