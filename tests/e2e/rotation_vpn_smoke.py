"""Run both native test URIs with the matching Xray binary on a Linux controller."""
from __future__ import annotations

import argparse
import base64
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
            return {"transport": proxy["streamSettings"]["network"], "security": proxy["streamSettings"]["security"], "http_status": 200}
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle-file", required=True, type=Path)
    parser.add_argument("--xray", required=True)
    args = parser.parse_args()
    raw = args.bundle_file.read_text().strip()
    if not raw.startswith("vless://"):
        raw = base64.b64decode(raw).decode()
    links = [line for line in raw.splitlines() if line.startswith("vless://")]
    if len(links) != 2:
        raise ValueError("expected exactly two isolated test configurations")
    with tempfile.TemporaryDirectory(prefix="balagan-vpn-test-") as work:
        results = [smoke(args.xray, link, Path(work)) for link in links]
    print(json.dumps({"passed": results}))


if __name__ == "__main__":
    main()
