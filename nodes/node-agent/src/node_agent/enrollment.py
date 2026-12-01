from __future__ import annotations

import os
import platform
import secrets
import ssl
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from .identity import IdentityStore


class EnrollmentError(RuntimeError):
    pass


class EnrollmentClient:
    def __init__(
        self,
        core_url: str,
        identity_store: IdentityStore,
        client: httpx.AsyncClient | None = None,
        *,
        ca_path: Path | None = None,
        rotation_test: bool = False,
    ) -> None:
        self.core_url = core_url.rstrip("/")
        self.identity_store = identity_store
        self._client = client
        self.ca_path = ca_path
        self.rotation_test = rotation_test

    async def enroll(
        self, token_path: Path, requested_name: str, node_agent_version: str
    ) -> dict:
        if not token_file_is_private(token_path):
            raise EnrollmentError("enrollment token file must be mode 0600 or stricter")
        token = token_path.read_text(encoding="utf-8").strip()
        if not token:
            raise EnrollmentError("enrollment token is empty")
        csr_pem = self.identity_store.create_csr(requested_name)
        request = {
            "schema_version": "1.0",
            "api_version": "1.0",
            "message_id": str(uuid.uuid4()),
            "correlation_id": str(uuid.uuid4()),
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "enrollment_token": token,
            "request_nonce": secrets.token_urlsafe(24),
            "csr_pem": csr_pem,
            "node": {
                "requested_name": requested_name,
                "node_agent_version": node_agent_version,
                "os": {
                    "name": platform.system().lower(),
                    "version": platform.release(),
                    "arch": platform.machine(),
                },
            },
        }
        owns_client = self._client is None
        ssl_context = None
        if self.ca_path is not None:
            ssl_context = ssl.create_default_context()
            ssl_context.load_verify_locations(cafile=str(self.ca_path))
        client = self._client or httpx.AsyncClient(
            timeout=15, verify=ssl_context or True
        )
        try:
            response = await client.post(
                f"{self.core_url}/control/v1/{'rotation/enroll' if self.rotation_test else 'enroll'}",
                json=request,
            )
            response.raise_for_status()
            result = response.json()
            certificate = result.get("certificate", {}).get("certificate_chain_pem")
            node_id = result.get("node_id")
            if not isinstance(certificate, str) or not isinstance(node_id, int):
                raise EnrollmentError("Core returned an incomplete enrollment response")
            self.identity_store.save_certificate(certificate)
            token_path.unlink()
            return result
        except (httpx.HTTPError, OSError, ValueError) as exc:
            raise EnrollmentError(str(exc)) from exc
        finally:
            if owns_client:
                await client.aclose()


def token_file_is_private(path: Path) -> bool:
    return path.exists() and (os.stat(path).st_mode & 0o077) == 0


class CertificateRotationClient:
    def __init__(
        self,
        core_url: str,
        identity_store: IdentityStore,
        client: httpx.AsyncClient | None = None,
        *,
        ca_path: Path | None = None,
    ) -> None:
        self.core_url = core_url.rstrip("/")
        self.identity_store = identity_store
        self._client = client
        self.ca_path = ca_path

    async def renew_if_due(
        self,
        *,
        node_id: str,
        requested_name: str,
        renew_before_days: int,
        now: datetime | None = None,
    ) -> bool:
        current_time = (now or datetime.now(UTC)).astimezone(UTC)
        if self.identity_store.certificate_not_after() > current_time + timedelta(
            days=renew_before_days
        ):
            return False

        csr_pem = self.identity_store.create_csr(requested_name)
        owns_client = self._client is None
        ssl_context = ssl.create_default_context()
        if self.ca_path is not None:
            ssl_context.load_verify_locations(cafile=str(self.ca_path))
        client = self._client or httpx.AsyncClient(
            timeout=15,
            verify=ssl_context,
            cert=(
                str(self.identity_store.certificate_path),
                str(self.identity_store.private_key_path),
            ),
        )
        try:
            response = await client.post(
                f"{self.core_url}/control/v1/certificate/rotate",
                json={"schema_version": "1.0", "csr_pem": csr_pem},
            )
            response.raise_for_status()
            result = response.json()
            certificate = result.get("certificate", {}).get("certificate_chain_pem")
            if str(result.get("node_id")) != str(node_id) or not isinstance(
                certificate, str
            ):
                raise EnrollmentError("Core returned an incomplete rotation response")
            self.identity_store.save_certificate(certificate)
            return True
        except (httpx.HTTPError, OSError, ValueError) as exc:
            raise EnrollmentError(str(exc)) from exc
        finally:
            if owns_client:
                await client.aclose()
