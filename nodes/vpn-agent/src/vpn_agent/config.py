"""
Загрузка и валидация всей конфигурации агента:

  <base_dir>/<type>/config.yml
  <base_dir>/<type>/inbound.yml
  /opt/xui_api_config.json
  <base_dir>/secrets/backend_token

См. разделы 2-5, 7 ТЗ.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml


class ConfigError(Exception):
    """Любая проблема с чтением/содержимым конфигурации агента."""


# ---------------------------------------------------------------------------
# /opt/xui_api_config.json
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class XUIApiConfig:
    api_token: str
    port: int
    web_base_path: str
    local_api_url: str
    domain_name: str

    @classmethod
    def load(cls, path: Path) -> XUIApiConfig:
        data = _read_json(path)
        try:
            return cls(
                api_token=_require_str(data, "api_token", path),
                port=int(_require(data, "port", path)),
                web_base_path=str(data.get("web_base_path", "")),
                local_api_url=_require_str(data, "local_api_url", path),
                domain_name=_require_str(data, "domain_name", path),
            )
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{path}: некорректный формат ({exc})") from exc


# ---------------------------------------------------------------------------
# config.yml
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BackendConfig:
    url: str
    token_file: str


@dataclass(frozen=True)
class HttpConfig:
    # Локальный HTTP API агента (раздел 15 ТЗ). ТЗ не фиксирует адрес/порт,
    # поэтому по умолчанию слушаем только loopback — наружу агент должен
    # быть доступен через reverse-proxy/приватную сеть, которую настраивает
    # инфраструктура, а не сам агент.
    listen_host: str = "127.0.0.1"
    listen_port: int = 9090


@dataclass(frozen=True)
class HeartbeatConfig:
    enabled: bool = True
    interval_seconds: int = 30
    path: str = "/agents/heartbeat"


@dataclass(frozen=True)
class AgentSection:
    id: str


@dataclass(frozen=True)
class AgentFileConfig:
    agent: AgentSection
    backend: BackendConfig
    http: HttpConfig
    heartbeat: HeartbeatConfig

    @classmethod
    def load(cls, path: Path) -> AgentFileConfig:
        data = _read_yaml(path)

        agent_raw = _require(data, "agent", path)
        backend_raw = _require(data, "backend", path)

        agent = AgentSection(id=_require_str(agent_raw, "id", path, prefix="agent."))
        backend = BackendConfig(
            url=_require_str(backend_raw, "url", path, prefix="backend."),
            token_file=_require_str(backend_raw, "token_file", path, prefix="backend."),
        )

        http_raw = data.get("http") or {}
        http_host = http_raw.get("listen_host", HttpConfig.listen_host)
        http_port = http_raw.get("listen_port", HttpConfig.listen_port)
        if not isinstance(http_host, str):
            raise ConfigError(f"{path}: http.listen_host должен быть строкой")
        if isinstance(http_port, bool) or not isinstance(http_port, int):
            raise ConfigError(f"{path}: http.listen_port должен быть integer")
        http = HttpConfig(
            listen_host=http_host,
            listen_port=http_port,
        )
        if http.listen_host not in {"127.0.0.1", "::1"}:
            raise ConfigError(
                f"{path}: http.listen_host должен быть loopback (127.0.0.1 или ::1)"
            )
        if not 1 <= http.listen_port <= 65535:
            raise ConfigError(
                f"{path}: http.listen_port должен быть в диапазоне 1..65535"
            )

        hb_raw = data.get("heartbeat") or {}
        heartbeat_enabled = hb_raw.get("enabled", HeartbeatConfig.enabled)
        if not isinstance(heartbeat_enabled, bool):
            raise ConfigError(f"{path}: heartbeat.enabled должен быть boolean")
        heartbeat = HeartbeatConfig(
            enabled=heartbeat_enabled,
            interval_seconds=int(
                hb_raw.get("interval_seconds", HeartbeatConfig.interval_seconds)
            ),
            path=str(hb_raw.get("path", HeartbeatConfig.path)),
        )

        # config.yml не должен содержать xui.* — это явное требование ТЗ
        # (раздел 4). Ловим типичную ошибку конфигурации сразу и явно.
        if "xui" in data:
            raise ConfigError(
                f"{path}: секция 'xui' запрещена в config.yml — параметры x-ui "
                f"берутся только из /opt/xui_api_config.json (раздел 4 ТЗ)"
            )

        return cls(agent=agent, backend=backend, http=http, heartbeat=heartbeat)


# ---------------------------------------------------------------------------
# inbound.yml
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int


@dataclass(frozen=True)
class RealityParams:
    sni: str
    fingerprint: str
    public_key: str
    short_id: str


@dataclass(frozen=True)
class XHttpParams:
    path: str
    host: str | None = None
    mode: str = "auto"
    sc_max_buffered_posts: int | None = None
    sc_max_each_post_bytes: int | None = None
    sc_stream_up_server_secs: int | None = None
    no_sse_header: bool | None = None
    x_padding_bytes: str | None = None
    x_padding_obfs_mode: bool | str | None = None
    x_padding_key: str | None = None
    x_padding_header: str | None = None
    x_padding_placement: str | None = None
    x_padding_method: str | None = None
    uplink_http_method: str | None = None
    session_placement: str | None = None
    session_key: str | None = None
    seq_placement: str | None = None
    seq_key: str | None = None
    uplink_data_placement: str | None = None
    uplink_data_key: str | None = None
    uplink_chunk_size: int | None = None


@dataclass(frozen=True)
class WebSocketParams:
    path: str
    host: str | None = None


@dataclass(frozen=True)
class GrpcParams:
    service_name: str
    multi_mode: bool = False


@dataclass(frozen=True)
class TlsParams:
    sni: str


@dataclass(frozen=True)
class HysteriaParams:
    version: int = 2
    udp_idle_timeout: int = 60
    salamander_password: str | None = None


@dataclass(frozen=True)
class ClientParams:
    flow: str | None = None
    security: str | None = None
    alpn: str | None = None
    fingerprint: str | None = None
    allow_insecure: bool | None = None
    ech_fq: str | None = None
    extra: dict[str, Any] | None = None
    extra_encoding: str = "single"
    include_encryption: bool = True
    encode_path: bool = True
    label: str | None = None


@dataclass(frozen=True)
class PublicProbeConfig:
    """Negative HTTP probe for an edge in front of an inbound.

    A plain HTTP request without an XHTTP session has a stable, configured
    response. This gives the agent a non-invasive way to verify
    DNS/TLS/CDN/tunnel/Nginx/Xray end-to-end without creating a synthetic VPN
    client or affecting user traffic.
    """

    url: str
    expected_status: int = 400
    timeout_seconds: int = 8
    cache_seconds: int = 15


@dataclass(frozen=True)
class InboundConfig:
    id: int
    protocol: str
    listen: Endpoint
    public: Endpoint
    network: str
    security: str
    reality: RealityParams | None = None
    xhttp: XHttpParams | None = None
    websocket: WebSocketParams | None = None
    grpc: GrpcParams | None = None
    hysteria: HysteriaParams | None = None
    tls: TlsParams | None = None
    client: ClientParams | None = None
    public_probe: PublicProbeConfig | None = None

    @classmethod
    def load(cls, path: Path) -> InboundConfig:
        data = _read_yaml(path)
        inbound = _require(data, "inbound", path)

        def endpoint(key: str) -> Endpoint:
            raw = _require(inbound, key, path, prefix="inbound.")
            return Endpoint(
                host=_require_str(raw, "host", path, prefix=f"inbound.{key}."),
                port=int(_require(raw, "port", path, prefix=f"inbound.{key}.")),
            )

        reality = None
        if "reality" in inbound:
            r = inbound["reality"]
            reality = RealityParams(
                sni=_require_str(r, "sni", path, prefix="inbound.reality."),
                fingerprint=_require_str(
                    r, "fingerprint", path, prefix="inbound.reality."
                ),
                public_key=_require_str(
                    r, "public_key", path, prefix="inbound.reality."
                ),
                short_id=_require_str(r, "short_id", path, prefix="inbound.reality."),
            )

        xhttp = None
        if "xhttp" in inbound:
            x = inbound["xhttp"]
            xhttp = XHttpParams(
                path=_require_str(x, "path", path, prefix="inbound.xhttp."),
                host=_optional_str(x, "host", path, prefix="inbound.xhttp."),
                mode=_optional_str(x, "mode", path, prefix="inbound.xhttp.") or "auto",
                sc_max_buffered_posts=_optional_int(
                    x, "scMaxBufferedPosts", path, prefix="inbound.xhttp."
                ),
                sc_max_each_post_bytes=_optional_int(
                    x, "scMaxEachPostBytes", path, prefix="inbound.xhttp."
                ),
                sc_stream_up_server_secs=_optional_int(
                    x, "scStreamUpServerSecs", path, prefix="inbound.xhttp."
                ),
                no_sse_header=_optional_bool(
                    x, "noSSEHeader", path, prefix="inbound.xhttp."
                ),
                x_padding_bytes=_optional_str(
                    x, "xPaddingBytes", path, prefix="inbound.xhttp."
                ),
                x_padding_obfs_mode=_optional_bool_or_str(
                    x, "xPaddingObfsMode", path, prefix="inbound.xhttp."
                ),
                x_padding_key=_optional_str(
                    x, "xPaddingKey", path, prefix="inbound.xhttp."
                ),
                x_padding_header=_optional_str(
                    x, "xPaddingHeader", path, prefix="inbound.xhttp."
                ),
                x_padding_placement=_optional_str(
                    x, "xPaddingPlacement", path, prefix="inbound.xhttp."
                ),
                x_padding_method=_optional_str(
                    x, "xPaddingMethod", path, prefix="inbound.xhttp."
                ),
                uplink_http_method=_optional_str(
                    x, "uplinkHTTPMethod", path, prefix="inbound.xhttp."
                ),
                session_placement=_optional_str(
                    x, "sessionPlacement", path, prefix="inbound.xhttp."
                ),
                session_key=_optional_str(
                    x, "sessionKey", path, prefix="inbound.xhttp."
                ),
                seq_placement=_optional_str(
                    x, "seqPlacement", path, prefix="inbound.xhttp."
                ),
                seq_key=_optional_str(x, "seqKey", path, prefix="inbound.xhttp."),
                uplink_data_placement=_optional_str(
                    x, "uplinkDataPlacement", path, prefix="inbound.xhttp."
                ),
                uplink_data_key=_optional_str(
                    x, "uplinkDataKey", path, prefix="inbound.xhttp."
                ),
                uplink_chunk_size=_optional_int(
                    x, "uplinkChunkSize", path, prefix="inbound.xhttp."
                ),
            )

        websocket = None
        if "websocket" in inbound:
            ws = inbound["websocket"]
            websocket = WebSocketParams(
                path=_require_str(ws, "path", path, prefix="inbound.websocket."),
                host=_optional_str(ws, "host", path, prefix="inbound.websocket."),
            )

        grpc = None
        if "grpc" in inbound:
            g = inbound["grpc"]
            grpc = GrpcParams(
                service_name=_require_str(
                    g, "service_name", path, prefix="inbound.grpc."
                ),
                multi_mode=_optional_bool(g, "multi_mode", path, prefix="inbound.grpc.")
                or False,
            )

        tls = None
        if "tls" in inbound:
            t = inbound["tls"]
            tls = TlsParams(sni=_require_str(t, "sni", path, prefix="inbound.tls."))

        hysteria = None
        if "hysteria" in inbound:
            h = inbound["hysteria"]
            hysteria = HysteriaParams(
                version=int(h.get("version", 2)),
                udp_idle_timeout=int(h.get("udp_idle_timeout", 60)),
                salamander_password=_optional_str(
                    h, "salamander_password", path, prefix="inbound.hysteria."
                ),
            )

        client = None
        if "client" in inbound:
            c = inbound["client"] or {}
            client = ClientParams(
                flow=_optional_str_allow_empty(
                    c, "flow", path, prefix="inbound.client."
                ),
                security=_optional_str(c, "security", path, prefix="inbound.client."),
                alpn=_optional_str(c, "alpn", path, prefix="inbound.client."),
                fingerprint=_optional_str(
                    c, "fingerprint", path, prefix="inbound.client."
                ),
                allow_insecure=_optional_bool(
                    c, "allowInsecure", path, prefix="inbound.client."
                ),
                ech_fq=_optional_str(c, "echfq", path, prefix="inbound.client."),
                extra=_optional_json_object(
                    c, "extra", path, prefix="inbound.client."
                ),
                extra_encoding=_optional_choice(
                    c,
                    "extraEncoding",
                    {"single", "double"},
                    path,
                    prefix="inbound.client.",
                )
                or "single",
                include_encryption=_optional_bool(
                    c, "includeEncryption", path, prefix="inbound.client."
                )
                if "includeEncryption" in c
                else True,
                encode_path=_optional_bool(
                    c, "encodePath", path, prefix="inbound.client."
                )
                if "encodePath" in c
                else True,
                label=_optional_str(c, "label", path, prefix="inbound.client."),
            )

        public_probe = None
        if "public_probe" in inbound:
            probe = _require(inbound, "public_probe", path, prefix="inbound.")
            if not isinstance(probe, dict):
                raise ConfigError(
                    f"{path}: поле 'inbound.public_probe' должно быть объектом"
                )
            probe_url = _require_str(
                probe, "url", path, prefix="inbound.public_probe."
            )
            parsed_probe_url = urlsplit(probe_url)
            if (
                parsed_probe_url.scheme != "https"
                or not parsed_probe_url.hostname
                or parsed_probe_url.username is not None
                or parsed_probe_url.password is not None
            ):
                raise ConfigError(
                    f"{path}: inbound.public_probe.url должен быть HTTPS URL без учётных данных"
                )
            expected_status = probe.get("expected_status", 400)
            timeout_seconds = probe.get("timeout_seconds", 8)
            cache_seconds = probe.get("cache_seconds", 15)
            for key, value, minimum, maximum in (
                ("expected_status", expected_status, 100, 599),
                ("timeout_seconds", timeout_seconds, 1, 30),
                ("cache_seconds", cache_seconds, 1, 300),
            ):
                if (
                    isinstance(value, bool)
                    or not isinstance(value, int)
                    or not minimum <= value <= maximum
                ):
                    raise ConfigError(
                        f"{path}: inbound.public_probe.{key} должен быть integer в диапазоне {minimum}..{maximum}"
                    )
            public_probe = PublicProbeConfig(
                url=probe_url,
                expected_status=expected_status,
                timeout_seconds=timeout_seconds,
                cache_seconds=cache_seconds,
            )

        network = _require_str(inbound, "network", path, prefix="inbound.")
        security = _require_str(inbound, "security", path, prefix="inbound.")

        if network == "xhttp" and xhttp is None:
            raise ConfigError(f"{path}: network=xhttp требует секцию inbound.xhttp")
        if network == "ws" and websocket is None:
            raise ConfigError(
                f"{path}: network=ws требует секцию inbound.websocket"
            )
        if network == "grpc" and grpc is None:
            raise ConfigError(f"{path}: network=grpc требует секцию inbound.grpc")
        if network == "hysteria" and hysteria is None:
            raise ConfigError(f"{path}: network=hysteria требует секцию inbound.hysteria")
        if security == "reality" and reality is None:
            raise ConfigError(
                f"{path}: security=reality требует секцию inbound.reality"
            )

        return cls(
            id=int(_require(inbound, "id", path, prefix="inbound.")),
            protocol=_require_str(inbound, "protocol", path, prefix="inbound."),
            listen=endpoint("listen"),
            public=endpoint("public"),
            network=network,
            security=security,
            reality=reality,
            xhttp=xhttp,
            websocket=websocket,
            grpc=grpc,
            hysteria=hysteria,
            tls=tls,
            client=client,
            public_probe=public_probe,
        )


# ---------------------------------------------------------------------------
# Итоговая сборка всех настроек
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    agent_type: str
    base_dir: Path
    agent: AgentSection
    backend: BackendConfig
    backend_token: str
    http: HttpConfig
    heartbeat: HeartbeatConfig
    inbound: InboundConfig
    xui: XUIApiConfig


def load_settings(
    base_dir: Path,
    agent_type: str,
    xui_config_path: Path = Path("/opt/xui_api_config.json"),
) -> Settings:
    agent_dir = base_dir / agent_type
    config_path = agent_dir / "config.yml"
    inbound_path = agent_dir / "inbound.yml"

    if not agent_dir.is_dir():
        raise ConfigError(
            f"директория агента не найдена: {agent_dir} "
            f"(проверьте --type/--base-dir и деплой Ansible)"
        )

    file_config = AgentFileConfig.load(config_path)
    inbound = InboundConfig.load(inbound_path)
    xui = XUIApiConfig.load(xui_config_path)

    token_path = Path(file_config.backend.token_file)
    backend_token = _read_secret(token_path)

    return Settings(
        agent_type=agent_type,
        base_dir=base_dir,
        agent=file_config.agent,
        backend=file_config.backend,
        backend_token=backend_token,
        http=file_config.http,
        heartbeat=file_config.heartbeat,
        inbound=inbound,
        xui=xui,
    )


# ---------------------------------------------------------------------------
# Вспомогательные функции чтения файлов
# ---------------------------------------------------------------------------


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigError(f"файл не найден: {path}")
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: невалидный YAML ({exc})") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: ожидался YAML-объект верхнего уровня")
    return data


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigError(f"файл не найден: {path}")
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path}: невалидный JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: ожидался JSON-объект верхнего уровня")
    return data


def _read_secret(path: Path) -> str:
    if not path.is_file():
        raise ConfigError(f"файл секрета не найден: {path}")
    token = path.read_text(encoding="utf-8").strip()
    if not token:
        raise ConfigError(f"файл секрета пуст: {path}")
    return token


def _require(data: dict[str, Any], key: str, path: Path, prefix: str = "") -> Any:
    if key not in data or data[key] is None:
        raise ConfigError(f"{path}: отсутствует обязательное поле '{prefix}{key}'")
    return data[key]


def _require_str(data: dict[str, Any], key: str, path: Path, prefix: str = "") -> str:
    value = _require(data, key, path, prefix)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{path}: поле '{prefix}{key}' должно быть непустой строкой")
    return value


def _optional_str(
    data: dict[str, Any], key: str, path: Path, prefix: str = ""
) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{path}: поле '{prefix}{key}' должно быть непустой строкой")
    return value


def _optional_str_allow_empty(
    data: dict[str, Any], key: str, path: Path, prefix: str = ""
) -> str | None:
    if key not in data or data[key] is None:
        return None
    value = data[key]
    if not isinstance(value, str):
        raise ConfigError(f"{path}: поле '{prefix}{key}' должно быть строкой")
    return value


def _optional_int(
    data: dict[str, Any], key: str, path: Path, prefix: str = ""
) -> int | None:
    value = data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{path}: поле '{prefix}{key}' должно быть integer")
    return value


def _optional_bool(
    data: dict[str, Any], key: str, path: Path, prefix: str = ""
) -> bool | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ConfigError(f"{path}: поле '{prefix}{key}' должно быть boolean")
    return value


def _optional_bool_or_str(
    data: dict[str, Any], key: str, path: Path, prefix: str = ""
) -> bool | str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, (bool, str)) or (isinstance(value, str) and not value):
        raise ConfigError(
            f"{path}: поле '{prefix}{key}' должно быть boolean или непустой строкой"
        )
    return value


def _optional_json_object(
    data: dict[str, Any], key: str, path: Path, prefix: str = ""
) -> dict[str, Any] | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ConfigError(f"{path}: поле '{prefix}{key}' должно быть объектом")
    try:
        json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            f"{path}: поле '{prefix}{key}' должно содержать JSON-совместимые значения"
        ) from exc
    return value


def _optional_choice(
    data: dict[str, Any],
    key: str,
    choices: set[str],
    path: Path,
    prefix: str = "",
) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or value not in choices:
        allowed = ", ".join(sorted(choices))
        raise ConfigError(
            f"{path}: поле '{prefix}{key}' должно быть одним из: {allowed}"
        )
    return value
