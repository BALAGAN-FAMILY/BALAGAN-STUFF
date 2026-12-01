"""Run both native test URIs with the matching Xray binary on a Linux controller."""
from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit


def outbound(uri: str) -> dict:
    parsed = urlsplit(uri)
    if parsed.scheme != "vless" or not parsed.hostname or not parsed.username:
        raise ValueError("invalid native test URI")
    query = {key: values[0] for key, values in parse_qs(parsed.query, keep_blank_values=True).items()}
    network, security = query["type"], query["security"]
    stream = {"network": network, "security": security}
    if security == "reality":
        stream["realitySettings"] = {
            "serverName": query["sni"], "fingerprint": query.get("fp", "chrome"),
            "publicKey": query["pbk"], "shortId": query.get("sid", ""),
            "spiderX": query.get("spx", "/"),
        }
    elif security == "tls":
        stream["tlsSettings"] = {
            "serverName": query["sni"], "fingerprint": query.get("fp", "chrome"),
            "alpn": query.get("alpn", "h2").split(","),
        }
    else:
        raise ValueError("unexpected test security")
    if network == "xhttp":
        extra = query.get("extra", "{}")
        for _ in range(3):
            try:
                settings = json.loads(extra)
                break
            except ValueError:
                extra = unquote(extra)
        else:
            raise ValueError("invalid XHTTP extra")
        settings.update(path=query["path"], host=query.get("host", ""), mode=query.get("mode", "packet-up"))
        stream["xhttpSettings"] = settings
    elif network != "tcp":
        raise ValueError("unexpected test transport")
    user = {"id": parsed.username, "encryption": query.get("encryption", "none")}
    if query.get("flow"):
        user["flow"] = query["flow"]
    return {"protocol": "vless", "settings": {"vnext": [{
        "address": parsed.hostname, "port": parsed.port or 443, "users": [user],
    }]}, "streamSettings": stream}


def smoke(binary: str, uri: str, directory: Path) -> dict:
    proxy = outbound(uri)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    config = directory / "client.json"
    config.write_text(json.dumps({
        "log": {"loglevel": "warning"},
        "inbounds": [{"listen": "127.0.0.1", "port": port, "protocol": "socks", "settings": {"auth": "noauth"}}],
        "outbounds": [proxy],
    }))
    config.chmod(0o600)
    with (directory / "client.log").open("w") as log:
        process = subprocess.Popen([binary, "run", "-config", str(config)], stdout=log, stderr=log)
        try:
            for _ in range(50):
                if process.poll() is not None:
                    raise RuntimeError("Xray rejected test client configuration")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.1)
            result = subprocess.run([
                "curl", "--silent", "--show-error", "--max-time", "30", "--output", "/dev/null",
                "--write-out", "%{http_code}", "--socks5-hostname", f"127.0.0.1:{port}", "https://example.com/",
            ], capture_output=True, text=True, timeout=35)
            if result.returncode or result.stdout.strip() != "200":
                raise RuntimeError("VPN data-plane request failed")
            exit_result = subprocess.run([
                "curl", "--fail", "--silent", "--show-error", "--ipv4", "--max-time", "30",
                "--socks5-hostname", f"127.0.0.1:{port}", "https://api.ipify.org?format=json",
            ], capture_output=True, text=True, timeout=35)
            if exit_result.returncode:
                raise RuntimeError("Helsinki egress IP check failed")
            exit_ip = str(ipaddress.IPv4Address(json.loads(exit_result.stdout)["ip"]))
            if not ipaddress.IPv4Address(exit_ip).is_global:
                raise RuntimeError("Helsinki egress is not public IPv4")
            return {"transport": proxy["streamSettings"]["network"], "security": proxy["streamSettings"]["security"], "http_status": 200, "exit_ip": exit_ip}
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main() -> None:
    from snapshot import digest, private_json

    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--candidate-ip", required=True)
    parser.add_argument("--rotation-id", required=True)
    args = parser.parse_args()
    work = args.work_dir
    state = json.loads((work / "test-state.json").read_text())
    egress_hash = digest((work / "test-egress.json").read_bytes())
    if state["egress_sha256"] != egress_hash:
        raise ValueError("test egress changed before probe")
    raw = (work / "subscriptions" / state["subscription_token"]).read_text().strip()
    links = base64.b64decode(raw, validate=True).decode().splitlines()
    if len(links) != 2 or len(set(links)) != 2:
        raise ValueError("expected two test configurations")
    with tempfile.TemporaryDirectory(prefix="helsinki-probe-", dir=work) as directory:
        results = [smoke("/usr/local/x-ui/bin/xray-linux-amd64", link, Path(directory)) for link in links]
    if any(item["exit_ip"] == args.candidate_ip for item in results):
        raise ValueError("test bypassed Helsinki via candidate IP")
    if {item["transport"] for item in results} != {"tcp", "xhttp"}:
        raise ValueError("missing test transport")
    private_json(work / "test-vpn-check.json", {"rotation_id": args.rotation_id,
                 "egress_sha256": egress_hash, "passed": results})


if __name__ == "__main__":
    main()
