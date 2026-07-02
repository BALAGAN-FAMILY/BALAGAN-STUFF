"""
HTTP-клиент к 3x-ui панели.

Auth flow:
  GET /  → <meta name="csrf-token" content="TOKEN"> → POST /login (form-encoded) + X-Csrf-Token
  Сессия 6ч. Auto-reauth при 401/403.

UUID ротация:
  После каждого update UUID меняется на стороне 3x-ui.
  После add/update всегда читаем фактический UUID через get_client.
"""
import json
import logging
import re
import uuid as _uuid
from datetime import datetime

import httpx

from app.xray_client.exceptions import (
    XrayAuthError,
    XrayClientNotFoundError,
    XrayNetworkError,
)
from app.xray_client.models import XrayClientInfo

logger = logging.getLogger(__name__)

_FLOW = "xtls-rprx-vision"


class XrayClient:
    def __init__(self, panel_url: str, username: str, password: str) -> None:
        self._panel_url = panel_url.rstrip("/")
        self._username = username
        self._password = password
        self._csrf_token: str | None = None
        self._authenticated = False
        self._http = httpx.AsyncClient(
            timeout=30.0,
            follow_redirects=True,
        )

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    async def _authenticate(self) -> None:
        resp = await self._http.get(f"{self._panel_url}/")
        resp.raise_for_status()
        match = re.search(r'<meta name="csrf-token" content="([^"]+)"', resp.text)
        if not match:
            raise XrayAuthError(f"CSRF token not found at {self._panel_url}")
        self._csrf_token = match.group(1)

        resp = await self._http.post(
            f"{self._panel_url}/login",
            data={"username": self._username, "password": self._password, "loginSecret": ""},
            headers={"X-Csrf-Token": self._csrf_token},
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("success"):
            raise XrayAuthError(f"Login failed: {data.get('msg', 'unknown')}")
        self._authenticated = True
        logger.debug("Authenticated at %s", self._panel_url)

    async def _ensure_auth(self) -> None:
        if not self._authenticated:
            await self._authenticate()

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        await self._ensure_auth()
        url = f"{self._panel_url}{path}"
        headers = {"X-Csrf-Token": self._csrf_token, **kwargs.pop("headers", {})}
        try:
            resp = await self._http.request(method, url, headers=headers, **kwargs)
        except httpx.RequestError as exc:
            raise XrayNetworkError(f"Network error: {exc}") from exc

        if resp.status_code in (401, 403):
            self._authenticated = False
            await self._authenticate()
            headers["X-Csrf-Token"] = self._csrf_token
            try:
                resp = await self._http.request(method, url, headers=headers, **kwargs)
            except httpx.RequestError as exc:
                raise XrayNetworkError(f"Network error after reauth: {exc}") from exc

        try:
            data = resp.json()
        except Exception as exc:
            raise XrayNetworkError(f"Invalid JSON response from 3x-ui: {exc}") from exc

        if not data.get("success"):
            raise XrayNetworkError(f"3x-ui error: {data.get('msg', resp.text[:200])}")
        return data

    # ------------------------------------------------------------------
    # Inbound / client queries
    # ------------------------------------------------------------------

    async def _get_inbound_clients(self, inbound_id: int) -> list[XrayClientInfo]:
        data = await self._request("GET", f"/panel/api/inbounds/get/{inbound_id}")
        inbound = data.get("obj", {})
        settings_raw = inbound.get("settings", "{}")
        try:
            settings = json.loads(settings_raw) if isinstance(settings_raw, str) else settings_raw
        except json.JSONDecodeError:
            return []
        return [XrayClientInfo.from_dict(c) for c in settings.get("clients", [])]

    async def list_clients(self, inbound_id: int) -> list[XrayClientInfo]:
        return await self._get_inbound_clients(inbound_id)

    async def get_client(self, inbound_id: int, email: str) -> XrayClientInfo | None:
        clients = await self._get_inbound_clients(inbound_id)
        for c in clients:
            if c.email == email:
                return c
        return None

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    async def add_client(
        self,
        inbound_id: int,
        email: str,
        limit_ip: int,
        expires_at: datetime | None = None,
        enabled: bool = True,
    ) -> str:
        expiry_ms = int(expires_at.timestamp() * 1000) if expires_at else 0
        temp_uuid = str(_uuid.uuid4())

        await self._request("POST", "/panel/api/clients/add", json={
            "client": {
                "id": temp_uuid,
                "email": email,
                "flow": _FLOW,
                "limitIp": limit_ip,
                "totalGB": 0,
                "expiryTime": expiry_ms,
                "enable": enabled,
                "tgId": "",
                "subId": "",
            },
            "inboundIds": [inbound_id],
        })

        # Read back actual UUID (3x-ui may ignore temp_uuid and generate its own)
        actual = await self.get_client(inbound_id, email)
        if actual is None:
            raise XrayClientNotFoundError(f"Client {email} not found after add")
        logger.info("Added client %s on inbound %d, uuid=%s", email, inbound_id, actual.xray_uuid)
        return actual.xray_uuid

    async def update_client(
        self,
        inbound_id: int,
        email: str,
        *,
        expires_at: datetime | None = None,
        enabled: bool | None = None,
        limit_ip: int | None = None,
    ) -> str:
        current = await self.get_client(inbound_id, email)
        if current is None:
            raise XrayClientNotFoundError(f"Client {email} not found for update")

        expiry_ms = int(expires_at.timestamp() * 1000) if expires_at is not None else current.expiry_time_ms
        new_enabled = enabled if enabled is not None else current.enabled
        new_limit_ip = limit_ip if limit_ip is not None else current.limit_ip

        await self._request(
            "POST",
            f"/panel/api/clients/update/{email}",
            json={
                "id": current.xray_uuid,
                "email": email,
                "flow": current.flow,
                "limitIp": new_limit_ip,
                "totalGB": 0,
                "expiryTime": expiry_ms,
                "enable": new_enabled,
                "tgId": "",
                "subId": "",
                "inboundId": inbound_id,
            },
        )

        # UUID rotates after every update — read back
        updated = await self.get_client(inbound_id, email)
        if updated is None:
            raise XrayClientNotFoundError(f"Client {email} not found after update")
        logger.info("Updated client %s on inbound %d, new_uuid=%s", email, inbound_id, updated.xray_uuid)
        return updated.xray_uuid

    async def delete_client(self, inbound_id: int, email: str) -> None:
        existing = await self.get_client(inbound_id, email)
        if existing is None:
            logger.info("delete_client: %s not found, skipping (idempotent)", email)
            return
        await self._request("POST", f"/panel/api/clients/del/{email}", json={})
        logger.info("Deleted client %s from inbound %d", email, inbound_id)

    # ------------------------------------------------------------------

    async def close(self) -> None:
        await self._http.aclose()
