#!/usr/bin/env python3
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any


class EnsureError(RuntimeError):
    pass


XHTTP_MANAGED_SETTINGS = (
    "path",
    "mode",
    "scMaxBufferedPosts",
    "scMaxEachPostBytes",
    "scMinPostsIntervalMs",
    "scStreamUpServerSecs",
    "serverMaxHeaderBytes",
    "noSSEHeader",
    "noGRPCHeader",
    "enableXmux",
    "xPaddingBytes",
    "xPaddingObfsMode",
    "xPaddingKey",
    "xPaddingHeader",
    "xPaddingPlacement",
    "xPaddingMethod",
    "sessionIDPlacement",
    "sessionIDKey",
    "sessionIDTable",
    "sessionIDLength",
    "seqPlacement",
    "seqKey",
    "uplinkDataPlacement",
    "uplinkDataKey",
    "uplinkChunkSize",
    "uplinkHTTPMethod",
    "headers",
    "xmux",
)
SOCKOPT_INTEGER_SETTINGS = (
    "tcpKeepAliveIdle",
    "tcpKeepAliveInterval",
    "tcpUserTimeout",
)
SOCKOPT_STRING_SETTINGS = ("tcpcongestion",)
HTTP_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
SOCKOPT_VALUE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _as_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    return {}


def parse_x25519_output(output: str) -> tuple[str, str]:
    values: dict[str, str] = {}
    for line in output.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        values[re.sub(r"[^a-z]", "", key.lower())] = value.strip()
    private_key = values.get("privatekey") or values.get("private")
    public_key = (
        values.get("publickey")
        or values.get("public")
        or values.get("password")
        or values.get("passwordpublickey")
    )
    if not private_key or not public_key:
        raise EnsureError("could not parse Xray x25519 key pair")
    return private_key, public_key


def parse_x25519_public_key(output: str) -> str:
    values: dict[str, str] = {}
    for line in output.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        values[re.sub(r"[^a-z]", "", key.lower())] = value.strip()
    public_key = (
        values.get("publickey")
        or values.get("public")
        or values.get("password")
        or values.get("passwordpublickey")
    )
    if not public_key:
        raise EnsureError("could not parse Xray x25519 public key")
    return public_key


def generate_x25519(xray_binary: str) -> tuple[str, str]:
    result = subprocess.run(
        [xray_binary, "x25519"],
        check=True,
        capture_output=True,
        text=True,
    )
    return parse_x25519_output(result.stdout)


class XuiApi:
    def __init__(self, config: dict[str, Any]) -> None:
        base = str(config["local_api_url"]).rstrip("/")
        path = str(config.get("web_base_path") or "").strip("/")
        self.base_url = f"{base}/{path}" if path else base
        self.token = str(config["api_token"])

    def request(self, path: str, payload: dict[str, Any] | None = None) -> Any:
        body = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(
            f"{self.base_url}/{path.lstrip('/')}",
            data=body,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            method="GET" if body is None else "POST",
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.load(response)
        if not isinstance(result, dict) or not result.get("success"):
            message = result.get("msg", "invalid response") if isinstance(result, dict) else "invalid response"
            raise EnsureError(f"x-ui API failed: {message}")
        return result.get("obj")

    def list_inbounds(self) -> list[dict[str, Any]]:
        result = self.request("panel/api/inbounds/list") or []
        if not isinstance(result, list):
            raise EnsureError("x-ui inbound list is not an array")
        return result

    def add(self, payload: dict[str, Any]) -> None:
        self.request("panel/api/inbounds/add", payload)

    def update(self, inbound_id: int, payload: dict[str, Any]) -> None:
        self.request(f"panel/api/inbounds/update/{inbound_id}", payload)


def _reality_material(
    instance: dict[str, Any],
    existing_stream: dict[str, Any],
    saved: dict[str, Any],
    xray_binary: str,
) -> dict[str, str]:
    declared = instance["inbound"].get("reality") or {}
    existing = existing_stream.get("realitySettings") or {}
    private_key = (
        declared.get("private_key")
        or existing.get("privateKey")
        or saved.get("private_key")
    )
    public_key = declared.get("public_key") or saved.get("public_key")
    if not private_key:
        private_key, public_key = generate_x25519(xray_binary)
    elif not public_key:
        result = subprocess.run(
            [xray_binary, "x25519", "-i", private_key],
            check=True,
            capture_output=True,
            text=True,
        )
        public_key = parse_x25519_public_key(result.stdout)
    short_ids = existing.get("shortIds") or []
    short_id = (
        declared.get("short_id")
        or (short_ids[0] if short_ids else None)
        or saved.get("short_id")
        or secrets.token_hex(8)
    )
    return {
        "private_key": str(private_key),
        "public_key": str(public_key),
        "short_id": str(short_id),
    }


def _hysteria_material(
    instance: dict[str, Any],
    existing_stream: dict[str, Any],
    saved: dict[str, Any],
) -> dict[str, str]:
    declared = (instance["inbound"].get("hysteria") or {}).get("salamander_password")
    finalmask = existing_stream.get("finalmask") or {}
    udp_masks = finalmask.get("udp") or []
    existing_password = None
    for mask in udp_masks:
        if mask.get("type") == "salamander":
            existing_password = (mask.get("settings") or {}).get("password")
            break
    password = declared or existing_password or saved.get("salamander_password")
    if not password:
        password = secrets.token_urlsafe(24)
    return {"salamander_password": str(password)}


def _build_stream(
    instance: dict[str, Any],
    existing_stream: dict[str, Any],
    saved: dict[str, Any],
    xray_binary: str,
    tls_certificate: str,
    tls_private_key: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    inbound = instance["inbound"]
    network = inbound["network"]
    security = inbound["security"]
    stream: dict[str, Any] = {"network": network, "security": security}
    resolved: dict[str, str] = {}

    if network == "xhttp":
        declared_xhttp = inbound["xhttp"]
        xhttp = {
            key: copy.deepcopy(value)
            for key, value in declared_xhttp.items()
            if key in XHTTP_MANAGED_SETTINGS and value not in (None, "")
        }
        stream["xhttpSettings"] = xhttp
        if instance.get("profile") == "xhttp-cdn":
            xhttp.setdefault("uplinkHTTPMethod", "OPTIONS")
            client = inbound.get("client") or {}
            proxy = {
                "forceTls": "tls",
                "dest": str(inbound["public"]["host"]),
                "port": int(inbound["public"]["port"]),
                "remark": "",
                "sni": str(inbound["public"]["host"]),
                "fingerprint": str(client.get("fingerprint") or "chrome"),
            }
            if client.get("alpn"):
                proxy["alpn"] = [str(client["alpn"])]
            stream["externalProxy"] = [proxy]
    elif network == "grpc":
        grpc = inbound.get("grpc") or {}
        existing_grpc = existing_stream.get("grpcSettings") or {}
        service_name = (
            grpc.get("service_name")
            or existing_grpc.get("serviceName")
            or saved.get("service_name")
            or f"balagan-{secrets.token_hex(12)}"
        )
        stream["grpcSettings"] = {
            "serviceName": service_name,
            "authority": "",
            "multiMode": bool(grpc.get("multi_mode", False)),
        }
        resolved["service_name"] = str(service_name)
    elif network == "tcp":
        stream["tcpSettings"] = {"acceptProxyProtocol": False, "header": {"type": "none"}}
    elif network == "hysteria":
        hysteria = inbound.get("hysteria") or {}
        material = _hysteria_material(instance, existing_stream, saved)
        stream["hysteriaSettings"] = {
            "version": int(hysteria.get("version", 2)),
            "udpIdleTimeout": int(hysteria.get("udp_idle_timeout", 60)),
        }
        stream["finalmask"] = {
            "udp": [
                {
                    "type": "salamander",
                    "settings": {"password": material["salamander_password"]},
                }
            ]
        }
        resolved.update(material)
    else:
        raise EnsureError(f"unsupported network: {network}")

    declared_sockopt = inbound.get("sockopt") or {}
    trusted_xff = declared_sockopt.get("trustedXForwardedFor") or []
    if trusted_xff and (
        not isinstance(trusted_xff, list)
        or not all(
            isinstance(header, str) and HTTP_HEADER_NAME.fullmatch(header)
            for header in trusted_xff
        )
    ):
        raise EnsureError(
            "sockopt.trustedXForwardedFor must contain valid HTTP header names"
        )
    managed_sockopt: dict[str, Any] = {}
    if trusted_xff:
        managed_sockopt["trustedXForwardedFor"] = list(dict.fromkeys(trusted_xff))
    for key in SOCKOPT_INTEGER_SETTINGS:
        value = declared_sockopt.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise EnsureError(f"sockopt.{key} must be a positive integer")
        managed_sockopt[key] = value
    for key in SOCKOPT_STRING_SETTINGS:
        value = declared_sockopt.get(key)
        if value in (None, ""):
            continue
        if not isinstance(value, str) or not SOCKOPT_VALUE.fullmatch(value):
            raise EnsureError(f"sockopt.{key} must be a safe non-empty value")
        managed_sockopt[key] = value
    if managed_sockopt:
        stream["sockopt"] = managed_sockopt

    if security == "reality":
        material = _reality_material(instance, existing_stream, saved, xray_binary)
        reality = inbound["reality"]
        sni = str(reality["sni"])
        stream["realitySettings"] = {
            "show": False,
            "xver": 0,
            "target": f"{sni}:443",
            "serverNames": [sni],
            "privateKey": material["private_key"],
            "shortIds": [material["short_id"]],
            "settings": {
                "publicKey": material["public_key"],
                "fingerprint": str(reality.get("fingerprint", "chrome")),
                "serverName": sni,
                "spiderX": "/",
            },
        }
        resolved.update(material)
    elif security == "tls":
        sni = str((inbound.get("tls") or {}).get("sni") or inbound["public"]["host"])
        client_fingerprint = str(
            (inbound.get("client") or {}).get("fingerprint") or "chrome"
        )
        stream["tlsSettings"] = {
            "serverName": sni,
            "minVersion": "1.2",
            "maxVersion": "1.3",
            "rejectUnknownSni": True,
            "certificates": [
                {
                    "certificateFile": tls_certificate,
                    "keyFile": tls_private_key,
                    "usage": "encipherment",
                    "ocspStapling": 0,
                    "oneTimeLoading": False,
                    "buildChain": False,
                }
            ],
            "alpn": ["h3"] if network == "hysteria" else (["h2"] if network == "grpc" else ["h2", "http/1.1"]),
            "settings": {"fingerprint": client_fingerprint},
        }
    elif security != "none":
        raise EnsureError(f"unsupported security: {security}")
    return stream, resolved


def _managed_signature(inbound: dict[str, Any]) -> dict[str, Any]:
    stream = _as_object(inbound.get("streamSettings"))
    network = stream.get("network")
    security = stream.get("security")
    signature: dict[str, Any] = {
        "listen": inbound.get("listen") or "",
        "port": int(inbound.get("port") or 0),
        "protocol": inbound.get("protocol"),
        "network": network,
        "security": security,
    }
    if network == "xhttp":
        settings = stream.get("xhttpSettings") or {}
        signature["transport"] = {
            key: copy.deepcopy(settings.get(key))
            for key in XHTTP_MANAGED_SETTINGS
        }
        signature["externalProxy"] = copy.deepcopy(stream.get("externalProxy") or [])
    elif network == "grpc":
        settings = stream.get("grpcSettings") or {}
        signature["transport"] = {
            "serviceName": settings.get("serviceName"),
            "multiMode": bool(settings.get("multiMode", False)),
        }
    elif network == "tcp":
        signature["transport"] = {"header": "none"}
    elif network == "hysteria":
        settings = stream.get("hysteriaSettings") or {}
        signature["transport"] = {
            "version": settings.get("version"),
            "udpIdleTimeout": settings.get("udpIdleTimeout"),
            "finalmask": copy.deepcopy(stream.get("finalmask") or {}),
        }
    sockopt = stream.get("sockopt") or {}
    signature["sockopt"] = {
        "trustedXForwardedFor": list(sockopt.get("trustedXForwardedFor") or []),
        **{key: sockopt.get(key) for key in SOCKOPT_INTEGER_SETTINGS},
        **{key: sockopt.get(key) for key in SOCKOPT_STRING_SETTINGS},
    }
    if security == "reality":
        settings = stream.get("realitySettings") or {}
        signature["reality"] = {
            "target": settings.get("target"),
            "serverNames": settings.get("serverNames") or [],
            "privateKey": settings.get("privateKey"),
            "shortIds": settings.get("shortIds") or [],
            "publicKey": (settings.get("settings") or {}).get("publicKey"),
            "fingerprint": (settings.get("settings") or {}).get("fingerprint"),
            "serverName": (settings.get("settings") or {}).get("serverName"),
            "spiderX": (settings.get("settings") or {}).get("spiderX"),
        }
    elif security == "tls":
        settings = stream.get("tlsSettings") or {}
        certificates = settings.get("certificates") or [{}]
        signature["tls"] = {
            "serverName": settings.get("serverName"),
            "certificateFile": certificates[0].get("certificateFile"),
            "keyFile": certificates[0].get("keyFile"),
            "alpn": settings.get("alpn") or [],
            "fingerprint": (settings.get("settings") or {}).get("fingerprint"),
        }
    return signature


def _payload(
    instance: dict[str, Any],
    stream: dict[str, Any],
    existing: dict[str, Any] | None,
) -> dict[str, Any]:
    inbound = instance["inbound"]
    existing_settings = _as_object(existing.get("settings")) if existing else {}
    existing_settings.setdefault("clients", [])
    protocol = str(inbound.get("protocol", "vless"))
    if protocol == "vless":
        existing_settings.setdefault("decryption", "none")
        existing_settings.setdefault("encryption", "none")
        existing_settings.setdefault("fallbacks", [])
    elif protocol == "hysteria":
        existing_settings["version"] = 2
    listen_host = str(inbound["listen"]["host"])
    return {
        "up": int((existing or {}).get("up") or 0),
        "down": int((existing or {}).get("down") or 0),
        "total": int((existing or {}).get("total") or 0),
        "remark": instance.get("xui_remark") or instance["instance_id"],
        "enable": True,
        "expiryTime": 0,
        "trafficReset": "never",
        "listen": "" if listen_host in {"0.0.0.0", "::"} else listen_host,
        "port": int(inbound["listen"]["port"]),
        "protocol": protocol,
        "settings": json.dumps(existing_settings, separators=(",", ":")),
        "streamSettings": json.dumps(stream, separators=(",", ":")),
        "tag": str((existing or {}).get("tag") or f"balagan-{instance['instance_id']}"),
        "sniffing": json.dumps(
            {"enabled": True, "destOverride": ["http", "tls", "quic"], "metadataOnly": False, "routeOnly": False},
            separators=(",", ":"),
        ),
        "shareAddrStrategy": "custom",
        "shareAddr": str(inbound["public"]["host"]),
    }


def ensure(
    api: XuiApi,
    desired: dict[str, Any],
    saved_state: dict[str, Any],
    *,
    xray_binary: str,
    tls_certificate: str,
    tls_private_key: str,
) -> tuple[bool, list[dict[str, Any]], dict[str, Any]]:
    declared_instances = desired["instances"]
    instances = [item for item in declared_instances if item.get("enabled", True)]
    disabled_instances = [
        item for item in declared_instances if not item.get("enabled", True)
    ]
    instance_ids = [str(item["instance_id"]) for item in declared_instances]
    remarks = [
        str(item.get("xui_remark") or item["instance_id"])
        for item in declared_instances
    ]
    if len(instance_ids) != len(set(instance_ids)):
        raise EnsureError("duplicate instance_id in desired state")
    if len(remarks) != len(set(remarks)):
        raise EnsureError("duplicate xui_remark in desired state")
    existing_list = api.list_inbounds()
    by_remark: dict[str, list[dict[str, Any]]] = {}
    for item in existing_list:
        by_remark.setdefault(str(item.get("remark")), []).append(item)
    changed = False
    resolved_instances: list[dict[str, Any]] = []
    new_state: dict[str, Any] = {"instances": {}}

    for instance in disabled_instances:
        instance_id = str(instance["instance_id"])
        xui_remark = str(instance.get("xui_remark") or instance_id)
        matches = by_remark.get(xui_remark, [])
        if len(matches) > 1:
            raise EnsureError(f"multiple x-ui inbounds have remark={xui_remark}")
        if matches and bool(matches[0].get("enable", True)):
            payload = {key: value for key, value in matches[0].items() if key != "id"}
            payload["enable"] = False
            api.update(int(matches[0]["id"]), payload)
            changed = True

    for instance in instances:
        instance_id = str(instance["instance_id"])
        xui_remark = str(instance.get("xui_remark") or instance_id)
        matches = by_remark.get(xui_remark, [])
        if len(matches) > 1:
            raise EnsureError(f"multiple x-ui inbounds have remark={xui_remark}")
        existing = matches[0] if matches else None
        existing_stream = _as_object(existing.get("streamSettings")) if existing else {}
        saved = (saved_state.get("instances") or {}).get(instance_id) or {}
        stream, material = _build_stream(
            instance,
            existing_stream,
            saved,
            xray_binary,
            tls_certificate,
            tls_private_key,
        )
        payload = _payload(instance, stream, existing)
        expected_for_signature = {
            "listen": payload["listen"],
            "port": payload["port"],
            "protocol": payload["protocol"],
            "streamSettings": stream,
        }
        if existing is None:
            api.add(payload)
            changed = True
        elif _managed_signature(existing) != _managed_signature(expected_for_signature):
            api.update(int(existing["id"]), payload)
            changed = True

        refreshed = [
            item for item in api.list_inbounds() if item.get("remark") == xui_remark
        ]
        if len(refreshed) != 1:
            raise EnsureError(f"inbound {instance_id} could not be uniquely resolved")
        resolved = copy.deepcopy(instance)
        resolved["inbound"]["id"] = int(refreshed[0]["id"])
        if resolved["inbound"]["security"] == "reality":
            reality = resolved["inbound"].setdefault("reality", {})
            reality["public_key"] = material["public_key"]
            reality["short_id"] = material["short_id"]
            reality.pop("private_key", None)
        if resolved["inbound"]["network"] == "grpc":
            resolved["inbound"].setdefault("grpc", {})["service_name"] = material["service_name"]
        if resolved["inbound"]["network"] == "hysteria":
            resolved["inbound"].setdefault("hysteria", {})["salamander_password"] = material["salamander_password"]
        new_state["instances"][instance_id] = material
        resolved_instances.append(resolved)
    return changed, resolved_instances, new_state


def _write_private_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--xui-config", required=True, type=Path)
    parser.add_argument(
        "--desired",
        required=True,
        help="path to the desired JSON declaration, or - to read it from stdin",
    )
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--xray-binary", required=True)
    parser.add_argument("--tls-certificate", required=True)
    parser.add_argument("--tls-private-key", required=True)
    args = parser.parse_args()

    config = json.loads(args.xui_config.read_text())
    desired = json.loads(
        sys.stdin.read() if args.desired == "-" else Path(args.desired).read_text()
    )
    saved_state = json.loads(args.state.read_text()) if args.state.exists() else {}
    changed, instances, state = ensure(
        XuiApi(config),
        desired,
        saved_state,
        xray_binary=args.xray_binary,
        tls_certificate=args.tls_certificate,
        tls_private_key=args.tls_private_key,
    )
    _write_private_json(args.state, state)
    print(json.dumps({"changed": changed, "instances": instances}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
