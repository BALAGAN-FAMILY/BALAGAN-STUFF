"""
XUIClient — единственное место в проекте, которое формирует HTTP-запросы
к x-ui. Остальной код агента работает только через методы этого класса
(раздел 11 ТЗ).

Аутентификация: Bearer <api_token> из /opt/xui_api_config.json.

ВАЖНО (допущение, стоит свериться с вашей реальной панелью):
ТЗ описывает x-ui как API, авторизуемое по единому api_token без
username/password. Реальные сборки 3x-ui обычно используют
cookie-based сессию, полученную через POST /login. Здесь реализована
модель "Bearer token в заголовке Authorization" как более простая и
соответствующая ТЗ буквально. Если ваша инсталляция 3x-ui на самом деле
требует сессионный логин — вся замена ограничивается этим файлом:
достаточно поменять реализацию _request()/аутентификации, наружный
интерфейс класса (get_inbound/add_client/delete_client/set_client_enabled)
менять не придётся.

Пути API соответствуют стандартному REST-интерфейсу панели x-ui:
  GET  /panel/api/inbounds/get/{id}
  POST /panel/api/inbounds/addClient
  POST /panel/api/inbounds/{id}/delClient/{clientId}
  POST /panel/api/inbounds/updateClient/{clientId}
  GET  /panel/api/clients/links/{email}
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import quote

import requests

logger = logging.getLogger("vpn_agent.xui")


class XUIError(Exception):
    """Базовая ошибка при работе с x-ui API."""


class XUIConnectionError(XUIError):
    """Не удалось достучаться до x-ui (сеть, таймаут, DNS и т.п.)."""


class XUIAPIError(XUIError):
    """x-ui ответил, но с ошибкой (HTTP-код >=400 или success=false)."""

    def __init__(self, message: str, status_code: int | None = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class XUINotFoundError(XUIAPIError):
    """Inbound или client не найден."""


class XUIClient:
    def __init__(
        self,
        base_url: str,
        api_token: str,
        web_base_path: str = "",
        timeout: float = 10.0,
        session: requests.Session | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._web_base_path = web_base_path.strip("/")
        self._timeout = timeout
        self._session = session or requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {api_token}",
                "Accept": "application/json",
            }
        )

    # -- низкоуровневые запросы -------------------------------------------

    def _url(self, path: str) -> str:
        parts = [self._base_url]
        if self._web_base_path:
            parts.append(self._web_base_path)
        parts.append(path.lstrip("/"))
        return "/".join(p.strip("/") for p in parts if p)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = self._url(path)
        try:
            resp = self._session.request(method, url, timeout=self._timeout, **kwargs)
        except requests.RequestException as exc:
            raise XUIConnectionError(
                f"не удалось подключиться к x-ui ({url}): {exc}"
            ) from exc

        if resp.status_code == 404:
            raise XUINotFoundError(
                f"x-ui вернул 404 на {method} {path}", status_code=404, body=resp.text
            )
        if resp.status_code >= 400:
            raise XUIAPIError(
                f"x-ui API ошибка {resp.status_code} на {method} {path}: {resp.text[:500]}",
                status_code=resp.status_code,
                body=resp.text,
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise XUIAPIError(
                f"x-ui вернул не-JSON ответ на {method} {path}: {resp.text[:500]}",
                status_code=resp.status_code,
                body=resp.text,
            ) from exc

        if isinstance(data, dict) and data.get("success") is False:
            raise XUIAPIError(
                data.get("msg", "x-ui API вернул success=false"),
                status_code=resp.status_code,
                body=data,
            )

        return data

    # -- inbound ------------------------------------------------------------

    def get_inbound(self, inbound_id: int) -> dict[str, Any]:
        """Возвращает объект inbound из x-ui. Кидает XUINotFoundError, если его нет."""
        data = self._request("GET", f"/panel/api/inbounds/get/{inbound_id}")
        obj = data.get("obj", data) if isinstance(data, dict) else data
        if not obj:
            raise XUINotFoundError(f"inbound {inbound_id} не найден", status_code=404)
        return obj

    def inbound_exists(self, inbound_id: int) -> bool:
        try:
            self.get_inbound(inbound_id)
            return True
        except XUINotFoundError:
            return False

    def list_clients(self, inbound_id: int) -> list[dict[str, Any]]:
        inbound = self.get_inbound(inbound_id)
        settings = inbound.get("settings")
        if isinstance(settings, str):
            try:
                settings = json.loads(settings) if settings else {}
            except json.JSONDecodeError as exc:
                raise XUIAPIError("x-ui вернул некорректные настройки inbound") from exc
        if (
            not isinstance(settings, dict)
            or not isinstance(settings.get("clients"), list)
            or any(not isinstance(item, dict) for item in settings["clients"])
        ):
            raise XUIAPIError("x-ui вернул некорректный список клиентов inbound")
        return list(settings["clients"])

    def find_client(self, inbound_id: int, uuid: str) -> dict[str, Any] | None:
        for client in self.list_clients(inbound_id):
            if any(client.get(key) == uuid for key in ("id", "auth", "password")):
                return client
        return None

    def get_client_links(self, email: str) -> list[str]:
        """Return the native 3x-ui share links used by Copy URL and QR."""

        encoded_email = quote(email, safe="")
        data = self._request("GET", f"/panel/api/clients/links/{encoded_email}")
        obj = data.get("obj", data) if isinstance(data, dict) else data
        if not isinstance(obj, list) or not all(isinstance(item, str) for item in obj):
            raise XUIAPIError(
                "x-ui вернул некорректный список client share links",
                body=data,
            )
        return obj

    def list_client_traffic(self, inbound_id: int) -> list[dict[str, Any]]:
        """Return non-negative absolute counters keyed by the client UUID.

        3x-ui exposes counters in ``clientStats`` and client identities in the
        inbound settings.  We deliberately join both collections here instead
        of trusting a free-form email from the statistics response.
        """

        inbound = self.get_inbound(inbound_id)
        settings = inbound.get("settings")
        if isinstance(settings, str):
            try:
                settings = json.loads(settings) if settings else {}
            except json.JSONDecodeError:
                settings = {}
        clients = list((settings or {}).get("clients") or [])
        uuid_by_email = {
            str(client.get("email")): str(
                client.get("id") or client.get("auth") or client.get("password")
            )
            for client in clients
            if client.get("email")
            and (client.get("id") or client.get("auth") or client.get("password"))
        }
        result: list[dict[str, Any]] = []
        for stats in inbound.get("clientStats") or []:
            email = str(stats.get("email") or "")
            client_id = uuid_by_email.get(email)
            if client_id is None:
                continue
            result.append(
                {
                    "uuid": client_id,
                    "upload_bytes": max(0, int(stats.get("up") or 0)),
                    "download_bytes": max(0, int(stats.get("down") or 0)),
                }
            )
        return result

    # -- client CRUD ----------------------------------------------------------

    def add_client(
        self,
        inbound_id: int,
        uuid: str,
        email: str | None = None,
        flow: str | None = None,
        protocol: str = "vless",
    ) -> dict[str, Any]:
        email = email or uuid
        credential_key = {"vless": "id", "trojan": "password", "hysteria": "auth"}.get(
            protocol
        )
        if credential_key is None:
            raise XUIAPIError(f"неподдерживаемый протокол клиента: {protocol}")
        client = {credential_key: uuid, "email": email, "enable": True}
        if flow and protocol == "vless":
            client["flow"] = flow
        payload = {
            "id": inbound_id,
            "settings": json.dumps({"clients": [client]}),
        }
        logger.info("adding client %s to inbound %s", uuid, inbound_id)
        try:
            return self._request("POST", "/panel/api/inbounds/addClient", json=payload)
        except XUINotFoundError:
            return self._request(
                "POST",
                "/panel/api/clients/add",
                json={
                    "client": {
                        credential_key: uuid,
                        "security": "auto",
                        "flow": flow or "",
                        "email": email,
                        "limitIp": 0,
                        "totalGB": 0,
                        "expiryTime": 0,
                        "enable": True,
                        "tgId": 0,
                        "subId": uuid,
                        "comment": "",
                        "reset": 0,
                    },
                    "inboundIds": [inbound_id],
                },
            )

    def delete_client(self, inbound_id: int, uuid: str) -> dict[str, Any]:
        logger.info("detaching client %s from inbound %s", uuid, inbound_id)
        client = self.find_client(inbound_id, uuid)
        if client is None:
            raise XUINotFoundError(
                f"client {uuid} не найден в inbound {inbound_id}", status_code=404
            )
        email = quote(str(client["email"]), safe="")
        try:
            result = self._request(
                "POST",
                f"/panel/api/clients/{email}/detach",
                json={"inboundIds": [inbound_id]},
            )
        except XUINotFoundError:
            return self._request("POST", f"/panel/api/clients/del/{email}")

        try:
            data = self._request("GET", f"/panel/api/clients/get/{email}")
        except XUINotFoundError:
            return result
        obj = data.get("obj", data) if isinstance(data, dict) else data
        inbound_ids = obj.get("inboundIds") if isinstance(obj, dict) else None
        if inbound_ids == []:
            self._request("POST", f"/panel/api/clients/del/{email}")
        return result

    def set_client_enabled(
        self, inbound_id: int, uuid: str, enabled: bool
    ) -> dict[str, Any]:
        client = self.find_client(inbound_id, uuid)
        if client is None:
            # find_client already proved the inbound and its client list exist.
            if not enabled:
                return {"success": True, "already_absent": True}
            raise XUINotFoundError(
                f"client {uuid} не найден в inbound {inbound_id}", status_code=404
            )
        client = dict(client)
        client["enable"] = enabled
        payload = {"id": inbound_id, "settings": json.dumps({"clients": [client]})}
        action = "enabling" if enabled else "disabling"
        logger.info("%s client %s in inbound %s", action, uuid, inbound_id)
        try:
            return self._request(
                "POST", f"/panel/api/inbounds/updateClient/{uuid}", json=payload
            )
        except XUINotFoundError:
            email = quote(str(client["email"]), safe="")
            return self._request(
                "POST",
                f"/panel/api/clients/update/{email}?inboundIds={inbound_id}",
                json=client,
            )
