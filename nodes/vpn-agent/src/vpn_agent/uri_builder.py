"""
Генерация готовой клиентской ссылки (vless://...) на основании UUID
и текущего inbound.yml. x-ui никогда не участвует в формировании этой
ссылки — он знает только listen-адрес, а клиенту нужен public-адрес
(разделы 13-14 ТЗ).
"""

from __future__ import annotations

from urllib.parse import quote, urlencode

from .config import InboundConfig


class UnsupportedNetworkError(ValueError):
    pass


def build_client_uri(uuid: str, agent_id: str, inbound: InboundConfig) -> str:
    """Возвращает vless://... для данного uuid по параметрам inbound.yml."""

    client_security = (
        inbound.client.security
        if inbound.client is not None and inbound.client.security
        else None
    )
    security = client_security or inbound.security
    params: dict[str, str] = {
        "type": inbound.network,
        "security": security,
        "encryption": "none",
    }

    if inbound.network == "tcp":
        _apply_reality_or_tls(params, inbound, security)
        if inbound.client and inbound.client.flow:
            params["flow"] = inbound.client.flow

    elif inbound.network == "xhttp":
        if inbound.xhttp is None:
            raise UnsupportedNetworkError("network=xhttp, но inbound.xhttp не задан")
        params["path"] = inbound.xhttp.path
        params["mode"] = inbound.xhttp.mode
        params["host"] = inbound.xhttp.host or inbound.public.host
        _apply_reality_or_tls(params, inbound, security)

    elif inbound.network == "grpc":
        if inbound.grpc is None:
            raise UnsupportedNetworkError("network=grpc, но inbound.grpc не задан")
        params["serviceName"] = inbound.grpc.service_name
        params["mode"] = "multi" if inbound.grpc.multi_mode else "gun"
        _apply_reality_or_tls(params, inbound, security)

    else:
        raise UnsupportedNetworkError(f"неизвестный network: {inbound.network!r}")

    _apply_client_params(params, inbound)
    query = urlencode(params, quote_via=quote, safe="")
    fragment = quote(agent_id)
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
    if client.fingerprint:
        params["fp"] = client.fingerprint
    if client.alpn:
        params["alpn"] = client.alpn
    if client.allow_insecure is not None:
        params["allowInsecure"] = "1" if client.allow_insecure else "0"
    if client.ech_fq:
        params["echfq"] = client.ech_fq
