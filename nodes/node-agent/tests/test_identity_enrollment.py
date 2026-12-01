from __future__ import annotations

import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from node_agent.enrollment import (
    CertificateRotationClient,
    EnrollmentClient,
    EnrollmentError,
)
from node_agent.identity import IdentityStore


def _certificate_for_csr(csr_pem: str) -> str:
    csr = x509.load_pem_x509_csr(csr_pem.encode())
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(csr.subject)
        .issuer_name(ca_name)
        .public_key(csr.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=7))
        .sign(ca_key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM).decode()


@pytest.mark.asyncio
@pytest.mark.parametrize("rotation_test", [False, True])
async def test_enrollment_keeps_private_key_local_and_deletes_token(
    tmp_path: Path,
    rotation_test: bool,
) -> None:
    token_path = tmp_path / "enrollment.token"
    token_path.write_text("synthetic-one-time-token", encoding="utf-8")
    token_path.chmod(0o600)
    store = IdentityStore(
        tmp_path / "identity/node.key", tmp_path / "identity/node.crt"
    )
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == (
            "/control/v1/rotation/enroll" if rotation_test else "/control/v1/enroll"
        )
        captured.update(json.loads(request.content))
        certificate = _certificate_for_csr(captured["csr_pem"])
        return httpx.Response(
            201,
            json={
                "node_id": 10,
                "certificate": {"certificate_chain_pem": certificate},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await EnrollmentClient(
        "https://core.example", store, client, rotation_test=rotation_test
    ).enroll(token_path, "test-node", "0.1.0")
    assert result["node_id"] == 10
    assert not token_path.exists()
    assert store.private_key_path.exists()
    assert store.certificate_path.exists()
    assert isinstance(result["node_id"], int)
    assert stat.S_IMODE(store.private_key_path.stat().st_mode) == 0o600
    assert "PRIVATE KEY" not in captured["csr_pem"]
    assert "private" not in json.dumps(captured).lower()
    await client.aclose()


@pytest.mark.asyncio
async def test_enrollment_rejects_world_readable_token(tmp_path: Path) -> None:
    token_path = tmp_path / "enrollment.token"
    token_path.write_text("synthetic", encoding="utf-8")
    token_path.chmod(0o644)
    store = IdentityStore(tmp_path / "node.key", tmp_path / "node.crt")
    with pytest.raises(EnrollmentError, match="0600"):
        await EnrollmentClient("https://core.example", store).enroll(
            token_path, "test-node", "0.1.0"
        )
    assert token_path.exists()


@pytest.mark.asyncio
async def test_failed_enrollment_preserves_token_for_retry(tmp_path: Path) -> None:
    token_path = tmp_path / "enrollment.token"
    token_path.write_text("synthetic", encoding="utf-8")
    token_path.chmod(0o600)
    store = IdentityStore(tmp_path / "node.key", tmp_path / "node.crt")
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(503))
    )
    with pytest.raises(EnrollmentError):
        await EnrollmentClient("https://core.example", store, client).enroll(
            token_path, "test-node", "0.1.0"
        )
    assert token_path.exists()
    await client.aclose()


@pytest.mark.asyncio
async def test_certificate_rotation_reuses_identity_key_when_due(
    tmp_path: Path,
) -> None:
    store = IdentityStore(
        tmp_path / "identity/node.key", tmp_path / "identity/node.crt"
    )
    original_csr = store.create_csr("test-node")
    store.save_certificate(_certificate_for_csr(original_csr))
    original_key = store.private_key_path.read_bytes()
    node_id = "10"

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "node_id": node_id,
                "certificate": {
                    "certificate_chain_pem": _certificate_for_csr(body["csr_pem"])
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    renewed = await CertificateRotationClient(
        "https://core.example", store, client
    ).renew_if_due(
        node_id=node_id,
        requested_name="test-node",
        renew_before_days=8,
    )

    assert renewed is True
    assert store.private_key_path.read_bytes() == original_key
    await client.aclose()


@pytest.mark.asyncio
async def test_certificate_rotation_skips_certificate_outside_window(
    tmp_path: Path,
) -> None:
    store = IdentityStore(tmp_path / "node.key", tmp_path / "node.crt")
    csr = store.create_csr("test-node")
    store.save_certificate(_certificate_for_csr(csr))
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: pytest.fail("rotation request must not be sent")
        )
    )
    renewed = await CertificateRotationClient(
        "https://core.example", store, client
    ).renew_if_due(
        node_id="10",
        requested_name="test-node",
        renew_before_days=1,
    )

    assert renewed is False
    await client.aclose()
