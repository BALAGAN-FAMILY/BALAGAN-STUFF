"""Fixed SSH handoff program. Reads only the runner's validated JSON stdin."""

import hashlib
import ipaddress
import json
import re
import subprocess
import sys
from pathlib import Path


def run(*args, check=True):
    return subprocess.run(args, check=check, capture_output=True, text=True)  # noqa: S603


def main():
    data = json.load(sys.stdin)
    from uuid import UUID

    identifier = str(UUID(data["id"]))
    candidate = str(ipaddress.IPv4Address(data["candidate_ip"]))
    port = int(data["panel_port"])
    if not 1024 <= port <= 65535:
        raise ValueError("panel port invalid")
    for name in ("node_container", "candidate_container"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", data[name]):
            raise ValueError("container invalid")
    root = Path("/var/lib/balagan/rotation-handoff")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    receipt = root / (identifier + ".json")
    chain = "BR" + hashlib.sha256(identifier.encode()).hexdigest()[:12]
    comment = "balagan-rotation-" + identifier
    node = data["node_container"]
    action = data["action"]
    if action == "freeze":
        if not receipt.exists():
            original = json.loads(run("docker", "inspect", node).stdout)[0]
            policy = original["HostConfig"]["RestartPolicy"]
            restart = policy["Name"] or "no"
            if restart == "on-failure" and policy.get("MaximumRetryCount"):
                restart += ":" + str(policy["MaximumRetryCount"])
            state = {
                "restart": restart,
                "ip_forward": run("sysctl", "-n", "net.ipv4.ip_forward").stdout.strip(),
            }
            descriptor = receipt.open("x", encoding="utf-8")
            receipt.chmod(0o600)
            with descriptor:
                json.dump(state, descriptor)
                descriptor.flush()
                import os

                os.fsync(descriptor.fileno())
        run("docker", "update", "--restart=no", node)
        run("docker", "stop", "--time=20", node)
        run("systemctl", "stop", "x-ui")
    elif action == "stop_candidate":
        containers = run(
            "docker", "container", "ls", "-a", "--format", "{{.Names}}"
        ).stdout.splitlines()
        if data["candidate_container"] not in containers:
            return
        run("docker", "update", "--restart=no", data["candidate_container"])
        run("docker", "stop", "--time=20", data["candidate_container"])
    elif action == "drain":
        run("sysctl", "-w", "net.ipv4.ip_forward=1")
        # Forward the old panel URL before bringing its listener back. Rules affect
        # external connections only; source Xray/loopback adapters retain old state.
        run("iptables", "-t", "nat", "-N", chain, check=False)
        rule = (
            "-p",
            "tcp",
            "--dport",
            str(port),
            "-m",
            "comment",
            "--comment",
            comment,
        )
        if run(
            "iptables", "-t", "nat", "-C", "PREROUTING", *rule, "-j", chain, check=False
        ).returncode:
            run("iptables", "-t", "nat", "-I", "PREROUTING", "1", *rule, "-j", chain)
        if run(
            "iptables",
            "-t",
            "nat",
            "-C",
            chain,
            "-p",
            "tcp",
            "-j",
            "DNAT",
            "--to-destination",
            candidate + ":" + str(port),
            check=False,
        ).returncode:
            run(
                "iptables",
                "-t",
                "nat",
                "-A",
                chain,
                "-p",
                "tcp",
                "-j",
                "DNAT",
                "--to-destination",
                candidate + ":" + str(port),
            )
        nat = (
            "-p",
            "tcp",
            "-d",
            candidate,
            "--dport",
            str(port),
            "-m",
            "comment",
            "--comment",
            comment,
            "-j",
            "MASQUERADE",
        )
        if run(
            "iptables", "-t", "nat", "-C", "POSTROUTING", *nat, check=False
        ).returncode:
            run("iptables", "-t", "nat", "-A", "POSTROUTING", *nat)
        run("systemctl", "start", "x-ui")
    elif action == "restore_source":
        rule = (
            "-p",
            "tcp",
            "--dport",
            str(port),
            "-m",
            "comment",
            "--comment",
            comment,
        )
        run(
            "iptables", "-t", "nat", "-D", "PREROUTING", *rule, "-j", chain, check=False
        )
        run("iptables", "-t", "nat", "-F", chain, check=False)
        run("iptables", "-t", "nat", "-X", chain, check=False)
        run(
            "iptables",
            "-t",
            "nat",
            "-D",
            "POSTROUTING",
            "-p",
            "tcp",
            "-d",
            candidate,
            "--dport",
            str(port),
            "-m",
            "comment",
            "--comment",
            comment,
            "-j",
            "MASQUERADE",
            check=False,
        )
        run("systemctl", "start", "x-ui")
        state = (
            json.loads(receipt.read_text())
            if receipt.exists()
            else {"restart": "unless-stopped"}
        )
        if state.get("ip_forward") in {"0", "1"}:
            run("sysctl", "-w", "net.ipv4.ip_forward=" + state["ip_forward"])
        run("docker", "update", "--restart=" + state["restart"], node)
        run("docker", "start", node)
    else:
        raise ValueError("unknown action")


if __name__ == "__main__":
    main()
