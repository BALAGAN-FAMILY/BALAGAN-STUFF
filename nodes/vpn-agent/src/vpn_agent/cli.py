"""
Точка входа `vpn-agent`.

Последовательность старта (раздел 10 ТЗ):
  читает config.yml
  читает inbound.yml
  читает /opt/xui_api_config.json
  читает backend_token
  подключается к x-ui API
  проверяет inbound.id
  подключается к backend и сообщает agent_id/status=ready
  поднимает HTTP API и остаётся слушать (heartbeat — в фоне)

Если inbound с указанным ID не существует — завершается с понятной
ошибкой и ненулевым кодом возврата. Агент НЕ создаёт inbound сам.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import uvicorn

from .api import create_app
from .config import ConfigError, Settings, load_settings
from .xui_client import XUIClient, XUIConnectionError, XUINotFoundError

logger = logging.getLogger("vpn_agent")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="vpn-agent",
        description="Агент, управляющий одним inbound x-ui и его клиентами.",
    )
    parser.add_argument(
        "--type",
        required=True,
        dest="agent_type",
        help="тип агента — определяет поддиректорию в base-dir (vless, xhttp, grpc, cdn, ...)",
    )
    parser.add_argument(
        "--base-dir",
        default="/etc/vpn-agents",
        help="базовая директория с конфигами агентов (по умолчанию: /etc/vpn-agents)",
    )
    parser.add_argument(
        "--xui-config",
        default="/opt/xui_api_config.json",
        help="путь к файлу с параметрами доступа к x-ui API",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser.parse_args(argv)


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _build_xui_client(settings: Settings) -> XUIClient:
    return XUIClient(
        base_url=settings.xui.local_api_url,
        api_token=settings.xui.api_token,
        web_base_path=settings.xui.web_base_path,
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _setup_logging(args.log_level)

    base_dir = Path(args.base_dir)
    xui_config_path = Path(args.xui_config)

    try:
        settings = load_settings(
            base_dir=base_dir,
            agent_type=args.agent_type,
            xui_config_path=xui_config_path,
        )
    except ConfigError as exc:
        logger.error("ошибка конфигурации: %s", exc)
        return 1

    xui = _build_xui_client(settings)

    try:
        xui.get_inbound(settings.inbound.id)
    except XUINotFoundError:
        logger.error(
            "inbound id=%s не найден в x-ui — агент не создаёт inbound'ы сам, "
            "настройте его в панели/через другой процесс перед запуском агента",
            settings.inbound.id,
        )
        return 1
    except XUIConnectionError as exc:
        logger.error(
            "не удалось подключиться к x-ui (%s): %s", settings.xui.local_api_url, exc
        )
        return 1

    logger.info(
        "agent_id=%s type=%s inbound_id=%s network=%s security=%s — inbound проверен, запускаю HTTP API на %s:%s",
        settings.agent.id,
        settings.agent_type,
        settings.inbound.id,
        settings.inbound.network,
        settings.inbound.security,
        settings.http.listen_host,
        settings.http.listen_port,
    )

    app = create_app(settings, xui)
    uvicorn.run(
        app,
        host=settings.http.listen_host,
        port=settings.http.listen_port,
        log_level=args.log_level.lower(),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
