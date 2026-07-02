"""HTTP-клиент к Backend Internal API (/internal/v1/)."""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

logger = logging.getLogger(__name__)


@dataclass
class NodeData:
    id: uuid.UUID
    name: str
    display_name: str
    panel_url: str
    panel_inbound_id: int
    limit_ip: int
    host: str
    xray_port: int
    reality_pbk: str
    reality_sid: str
    reality_sni: str
    reality_fp: str
    flow: str

    @classmethod
    def from_dict(cls, d: dict) -> "NodeData":
        return cls(
            id=uuid.UUID(d["id"]),
            name=d["name"],
            display_name=d["display_name"],
            panel_url=d["panel_url"],
            panel_inbound_id=d["panel_inbound_id"],
            limit_ip=d["limit_ip"],
            host=d["host"],
            xray_port=d["xray_port"],
            reality_pbk=d["reality_pbk"],
            reality_sid=d["reality_sid"],
            reality_sni=d["reality_sni"],
            reality_fp=d["reality_fp"],
            flow=d["flow"],
        )


@dataclass
class JobData:
    id: uuid.UUID
    user_id: uuid.UUID
    node_id: uuid.UUID
    operation: str
    payload: dict
    status: str
    attempts: int
    max_attempts: int

    @classmethod
    def from_dict(cls, d: dict) -> "JobData":
        return cls(
            id=uuid.UUID(d["id"]),
            user_id=uuid.UUID(d["user_id"]),
            node_id=uuid.UUID(d["node_id"]),
            operation=d["operation"],
            payload=d["payload"],
            status=d["status"],
            attempts=d["attempts"],
            max_attempts=d["max_attempts"],
        )


@dataclass
class JobWithNodeData:
    job: JobData
    node: NodeData

    @classmethod
    def from_dict(cls, d: dict) -> "JobWithNodeData":
        return cls(
            job=JobData.from_dict(d["job"]),
            node=NodeData.from_dict(d["node"]),
        )


@dataclass
class VpnClientData:
    id: uuid.UUID
    user_id: uuid.UUID
    node_id: uuid.UUID
    xray_uuid: str
    xray_email: str
    is_enabled: bool
    expires_at: datetime | None
    last_synced_at: datetime | None

    @classmethod
    def from_dict(cls, d: dict) -> "VpnClientData":
        return cls(
            id=uuid.UUID(d["id"]),
            user_id=uuid.UUID(d["user_id"]),
            node_id=uuid.UUID(d["node_id"]),
            xray_uuid=d["xray_uuid"],
            xray_email=d["xray_email"],
            is_enabled=d["is_enabled"],
            expires_at=_parse_dt(d.get("expires_at")),
            last_synced_at=_parse_dt(d.get("last_synced_at")),
        )


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


class BackendClient:
    def __init__(self, base_url: str) -> None:
        self._http = httpx.AsyncClient(base_url=base_url, timeout=30.0)

    async def _get(self, path: str, **params: Any) -> Any:
        resp = await self._http.get(path, params=params or None)
        resp.raise_for_status()
        return resp.json()

    async def _post(self, path: str, json: dict | None = None) -> Any:
        resp = await self._http.post(path, json=json)
        resp.raise_for_status()
        return resp.json()

    async def _patch(self, path: str, json: dict) -> Any:
        resp = await self._http.patch(path, json=json)
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------
    # Nodes
    # ------------------------------------------------------------------

    async def list_active_nodes(self) -> list[NodeData]:
        data = await self._get("/internal/v1/nodes")
        return [NodeData.from_dict(d) for d in data]

    # ------------------------------------------------------------------
    # Jobs
    # ------------------------------------------------------------------

    async def get_pending_jobs(self, limit: int = 10) -> list[JobWithNodeData]:
        data = await self._get("/internal/v1/jobs/pending", limit=limit)
        return [JobWithNodeData.from_dict(d) for d in data]

    async def mark_in_progress(self, job_id: uuid.UUID) -> JobData:
        data = await self._patch(f"/internal/v1/jobs/{job_id}", {"status": "in_progress"})
        return JobData.from_dict(data)

    async def mark_completed(self, job_id: uuid.UUID) -> JobData:
        data = await self._patch(f"/internal/v1/jobs/{job_id}", {"status": "completed"})
        return JobData.from_dict(data)

    async def mark_failed(self, job_id: uuid.UUID, error_message: str) -> JobData:
        data = await self._patch(
            f"/internal/v1/jobs/{job_id}",
            {"status": "failed", "error_message": error_message},
        )
        return JobData.from_dict(data)

    async def reset_stale_jobs(self) -> int:
        data = await self._post("/internal/v1/jobs/reset-stale")
        return data.get("reset_count", 0)

    async def create_job(
        self,
        user_id: uuid.UUID,
        node_id: uuid.UUID,
        operation: str,
        payload: dict,
        priority: int = 0,
    ) -> JobData:
        data = await self._post("/internal/v1/jobs", {
            "user_id": str(user_id),
            "node_id": str(node_id),
            "operation": operation,
            "payload": payload,
            "priority": priority,
        })
        return JobData.from_dict(data)

    # ------------------------------------------------------------------
    # VPN Clients
    # ------------------------------------------------------------------

    async def list_active_clients(self) -> list[VpnClientData]:
        data = await self._get("/internal/v1/vpn-clients/active")
        return [VpnClientData.from_dict(d) for d in data]

    async def register_vpn_client(
        self,
        user_id: uuid.UUID,
        node_id: uuid.UUID,
        xray_uuid: str,
        xray_email: str,
        is_enabled: bool = True,
        expires_at: datetime | None = None,
    ) -> VpnClientData:
        data = await self._post("/internal/v1/vpn-clients", {
            "user_id": str(user_id),
            "node_id": str(node_id),
            "xray_uuid": xray_uuid,
            "xray_email": xray_email,
            "is_enabled": is_enabled,
            "expires_at": expires_at.isoformat() if expires_at else None,
        })
        return VpnClientData.from_dict(data)

    async def update_vpn_client(
        self,
        client_id: uuid.UUID,
        *,
        xray_uuid: str | None = None,
        is_enabled: bool | None = None,
        expires_at: datetime | None = None,
        last_synced_at: datetime | None = None,
    ) -> VpnClientData:
        body: dict = {}
        if xray_uuid is not None:
            body["xray_uuid"] = xray_uuid
        if is_enabled is not None:
            body["is_enabled"] = is_enabled
        if expires_at is not None:
            body["expires_at"] = expires_at.isoformat()
        if last_synced_at is not None:
            body["last_synced_at"] = last_synced_at.isoformat()
        data = await self._patch(f"/internal/v1/vpn-clients/{client_id}", body)
        return VpnClientData.from_dict(data)

    # ------------------------------------------------------------------

    async def close(self) -> None:
        await self._http.aclose()
