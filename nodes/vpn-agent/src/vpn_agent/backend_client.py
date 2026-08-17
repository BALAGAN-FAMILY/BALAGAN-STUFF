"""
Общение агента с backend (разделы 17-18 ТЗ).

Backend недоступен для нас как спецификация API — ТЗ фиксирует только
сам факт: агент сообщает о готовности и периодически шлёт heartbeat,
чтобы backend мог определить online/offline/last_seen. Путь эндпоинта
вынесен в config.yml (heartbeat.path), чтобы не перевыпускать агент
при изменении API backend.

Heartbeat — best-effort: сетевые проблемы с backend не должны ронять
сам агент и его HTTP API (он всё ещё должен уметь отвечать backend'у
и обслуживать x-ui, когда backend снова станет доступен).
"""

from __future__ import annotations

import logging
from typing import Any

import requests

logger = logging.getLogger("vpn_agent.backend")


class BackendClient:
    def __init__(
        self, base_url: str, token: str, path: str, timeout: float = 10.0
    ) -> None:
        if not base_url.lower().startswith("https://"):
            raise ValueError("backend.url должен быть https:// (раздел 17 ТЗ)")
        self._url = base_url.rstrip("/") + path
        self._timeout = timeout
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
        )

    def _post(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        try:
            resp = self._session.post(self._url, json=payload, timeout=self._timeout)
            resp.raise_for_status()
            return resp.json() if resp.content else None
        except requests.RequestException as exc:
            logger.warning(
                "не удалось отправить статус на backend (%s): %s", self._url, exc
            )
            return None

    def report_ready(self, agent_id: str) -> None:
        self._post({"agent_id": agent_id, "status": "ready"})

    def heartbeat(self, agent_id: str) -> None:
        self._post({"agent_id": agent_id, "status": "online"})
