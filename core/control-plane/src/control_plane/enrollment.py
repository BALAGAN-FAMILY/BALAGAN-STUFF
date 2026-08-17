from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509.oid import NameOID
from sqlalchemy import select
from sqlalchemy.orm import Session

from .messages import timestamp
from .models import EnrollmentToken, Node, NodeCredential, utcnow
from .schemas import EnrollmentRequest
from .services import InvalidTransition, NotFound, token_hash


class EnrollmentAuthority:
    def __init__(
        self,
        session: Session,
        *,
        ca_certificate_path: Path | None,
        ca_private_key_path: Path | None,
        public_url: str,
        certificate_lifetime_days: int,
    ) -> None:
        self.session = session
        self.ca_certificate_path = ca_certificate_path
        self.ca_private_key_path = ca_private_key_path
        self.public_url = public_url.rstrip("/")
        self.certificate_lifetime_days = certificate_lifetime_days

    def create_token(
        self, *, name: str, pool: str | None, ttl_seconds: int
    ) -> tuple[str, datetime]:
        raw = secrets.token_urlsafe(48)
        expires_at = utcnow() + timedelta(seconds=ttl_seconds)
        self.session.add(
            EnrollmentToken(
                token_hash=token_hash(raw),
                requested_name=name,
                pool=pool,
                expires_at=expires_at,
            )
        )
        self.session.commit()
        return raw, expires_at

    def enroll(self, request: EnrollmentRequest) -> dict[str, Any]:
        if request.api_version.split(".", 1)[0] != "1":
            raise InvalidTransition("incompatible API version")
        record = self.session.scalar(
            select(EnrollmentToken).where(
                EnrollmentToken.token_hash == token_hash(request.enrollment_token)
            )
        )
        if record is None:
            raise NotFound("enrollment token not found")
        now = utcnow()
        csr_hash = hashlib.sha256(request.csr_pem.encode()).hexdigest()
        if record.consumed_at is not None:
            if (
                record.request_nonce == request.request_nonce
                and record.csr_hash == csr_hash
            ):
                return dict(record.response or {})
            raise InvalidTransition("enrollment token already consumed")
        if _as_utc(record.expires_at) <= now:
            raise InvalidTransition("enrollment token expired")
        if record.requested_name != request.node.requested_name:
            raise InvalidTransition("enrollment token is bound to another node name")

        ca_certificate, ca_private_key = self._load_ca()
        try:
            csr = x509.load_pem_x509_csr(request.csr_pem.encode())
        except ValueError as exc:
            raise InvalidTransition("invalid CSR") from exc
        if not csr.is_signature_valid:
            raise InvalidTransition("CSR signature is invalid")

        node = Node(
            name=record.requested_name,
            pool=record.pool,
            versions={"node-agent": request.node.node_agent_version},
        )
        self.session.add(node)
        self.session.flush()
        not_before = now - timedelta(minutes=1)
        not_after = now + timedelta(days=self.certificate_lifetime_days)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(
                x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, node.name)])
            )
            .issuer_name(ca_certificate.subject)
            .public_key(csr.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(not_before)
            .not_valid_after(not_after)
            .add_extension(
                x509.SubjectAlternativeName(
                    [
                        x509.UniformResourceIdentifier(
                            f"spiffe://balagan/nodes/{node.id}"
                        )
                    ]
                ),
                critical=False,
            )
            .sign(ca_private_key, hashes.SHA256())
        )
        leaf_pem = certificate.public_bytes(serialization.Encoding.PEM).decode()
        ca_pem = ca_certificate.public_bytes(serialization.Encoding.PEM).decode()
        fingerprint = f"sha256:{certificate.fingerprint(hashes.SHA256()).hex()}"
        self.session.add(
            NodeCredential(
                node_id=node.id,
                fingerprint=fingerprint,
                serial=format(certificate.serial_number, "X"),
                not_before=not_before,
                not_after=not_after,
            )
        )
        response = {
            "schema_version": "1.0",
            "api_version": "1.0",
            "message_id": str(uuid.uuid4()),
            "correlation_id": request.correlation_id or request.message_id,
            "timestamp": timestamp(),
            "status": "enrolled",
            "node_id": node.id,
            "certificate": {
                "certificate_chain_pem": leaf_pem + ca_pem,
                "serial": format(certificate.serial_number, "X"),
                "not_after": timestamp(not_after),
            },
            "endpoints": {
                "control_stream": (
                    f"{self.public_url.replace('https://', 'wss://')}/control/v1/stream"
                ),
                "desired_state": (
                    f"{self.public_url}/control/v1/nodes/{node.id}/desired-state"
                ),
            },
            "trust_bundle_sha256": (
                f"sha256:{ca_certificate.fingerprint(hashes.SHA256()).hex()}"
            ),
        }
        record.consumed_at = now
        record.request_nonce = request.request_nonce
        record.csr_hash = csr_hash
        record.response = response
        self.session.commit()
        return response

    def _load_ca(self) -> tuple[x509.Certificate, Any]:
        if self.ca_certificate_path is None or self.ca_private_key_path is None:
            raise InvalidTransition("Core CA is not configured")
        certificate = x509.load_pem_x509_certificate(
            self.ca_certificate_path.read_bytes()
        )
        private_key = serialization.load_pem_private_key(
            self.ca_private_key_path.read_bytes(), password=None
        )
        return certificate, private_key


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
