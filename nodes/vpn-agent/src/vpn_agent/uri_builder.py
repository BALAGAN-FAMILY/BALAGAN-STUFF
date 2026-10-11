"""
Генерация готовой клиентской ссылки (vless://...) на основании UUID
и текущего inbound.yml. x-ui никогда не участвует в формировании этой
ссылки — он знает только listen-адрес, а клиенту нужен public-адрес
(разделы 13-14 ТЗ).
"""

from __future__ import annotations

import json
from urllib.parse import quote, urlencode

from .config import InboundConfig


class UnsupportedNetworkError(ValueError):
    pass


def build_client_uri(uuid: str, agent_id: str, inbound: InboundConfig) -> str:
    """Возвращает клиентский URI по параметрам inbound.yml."""

    if inbound.protocol == "hysteria":
        if inbound.hysteria is None or not inbound.hysteria.salamander_password:
            raise UnsupportedNetworkError("Hysteria2 требует salamander password")
        params = {
            "sni": inbound.tls.sni if inbound.tls else inbound.public.host,
            "alpn": "h3",
            "insecure": "0",
            "obfs": "salamander",
            "obfs-password": inbound.hysteria.salamander_password,
        }
        if inbound.client and inbound.client.fingerprint:
            params["fp"] = inbound.client.fingerprint
        query = urlencode(params, quote_via=quote)
        return f"hysteria2://{uuid}@{inbound.public.host}:{inbound.public.port}?{query}#{quote(agent_id)}"

    if inbound.protocol == "trojan":
        if inbound.grpc is None:
            raise UnsupportedNetworkError("Trojan gRPC требует inbound.grpc")
        params = {
            "type": "grpc",
            "security": "tls",
            "sni": inbound.tls.sni if inbound.tls else inbound.public.host,
            "serviceName": inbound.grpc.service_name,
            "mode": "multi" if inbound.grpc.multi_mode else "gun",
        }
        _apply_client_params(params, inbound)
        query = urlencode(params, quote_via=quote)
        return f"trojan://{uuid}@{inbound.public.host}:{inbound.public.port}?{query}#{quote(agent_id)}"

    if inbound.protocol != "vless":
        raise UnsupportedNetworkError(f"неизвестный protocol: {inbound.protocol!r}")

    client_security = (
        inbound.client.security
        if inbound.client is not None and inbound.client.security
        else None
    )
    security = client_security or inbound.security
    params: dict[str, str] = {}
    client = inbound.client
    if client is not None and client.flow is not None:
        params["flow"] = client.flow
    params["type"] = inbound.network

    if inbound.network == "tcp":
        params["security"] = security
        _apply_encryption(params, inbound)
        _apply_reality_or_tls(params, inbound, security)

    elif inbound.network == "xhttp":
        if inbound.xhttp is None:
            raise UnsupportedNetworkError("network=xhttp, но inbound.xhttp не задан")
        params["host"] = inbound.xhttp.host or inbound.public.host
        params["path"] = inbound.xhttp.path
        params["mode"] = inbound.xhttp.mode
        _apply_extra(params, inbound)
        params["security"] = security
        _apply_encryption(params, inbound)
        _apply_reality_or_tls(params, inbound, security)

    elif inbound.network == "ws":
        if inbound.websocket is None:
            raise UnsupportedNetworkError(
                "network=ws, но inbound.websocket не задан"
            )
        params["host"] = inbound.websocket.host or inbound.public.host
        params["path"] = inbound.websocket.path
        params["security"] = security
        _apply_encryption(params, inbound)
        _apply_reality_or_tls(params, inbound, security)

    elif inbound.network == "grpc":
        if inbound.grpc is None:
            raise UnsupportedNetworkError("network=grpc, но inbound.grpc не задан")
        params["serviceName"] = inbound.grpc.service_name
        params["mode"] = "multi" if inbound.grpc.multi_mode else "gun"
        params["security"] = security
        _apply_encryption(params, inbound)
        _apply_reality_or_tls(params, inbound, security)

    else:
        raise UnsupportedNetworkError(f"неизвестный network: {inbound.network!r}")

    _apply_client_params(params, inbound)
    query_safe = ""
    if inbound.client and not inbound.client.encode_path:
        query_safe = "/"
    if inbound.client and inbound.client.extra_encoding == "double":
        query_safe += ":,"
    query = urlencode(params, quote_via=quote, safe=query_safe)
    label = inbound.client.label if inbound.client and inbound.client.label else agent_id
    fragment = quote(label)
    return (
        f"vless://{uuid}@{inbound.public.host}:{inbound.public.port}?{query}#{fragment}"
    )


def _apply_reality_or_tls(
    params: dict[str, str], inbound: InboundConfig, security: str
) -> None:
    if security == "reality":
        if inbound.reality is None:
            raise UnsupportedNetworkError(
                "security=reality, но inbound.reality не задан"
            )
        params["sni"] = inbound.reality.sni
        params["fp"] = inbound.reality.fingerprint
        params["pbk"] = inbound.reality.public_key
        params["sid"] = inbound.reality.short_id
    elif security == "tls":
        params["sni"] = inbound.tls.sni if inbound.tls else inbound.public.host
    # security == "none" -> ничего дополнительно добавлять не нужно


def _apply_client_params(params: dict[str, str], inbound: InboundConfig) -> None:
    client = inbound.client
    if client is None:
        return
    if client.alpn:
        params["alpn"] = client.alpn
    if client.fingerprint:
        params["fp"] = client.fingerprint
    if client.allow_insecure is not None:
        params["allowInsecure"] = "1" if client.allow_insecure else "0"
    if client.ech_fq:
        params["echfq"] = client.ech_fq


def _apply_encryption(params: dict[str, str], inbound: InboundConfig) -> None:
    if inbound.client is None or inbound.client.include_encryption:
        params["encryption"] = "none"


def _apply_extra(params: dict[str, str], inbound: InboundConfig) -> None:
    client = inbound.client
    if client is None or client.extra is None:
        return
    separators = (",", " : ") if client.extra_encoding == "double" else None
    value = json.dumps(
        client.extra, ensure_ascii=False, indent=2, separators=separators
    )
    if client.extra_encoding == "double":
        value = quote(value, safe=":,")
    params["extra"] = value
