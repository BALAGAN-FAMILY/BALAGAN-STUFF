from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from control_plane.enrollment import EnrollmentAuthority
from control_plane.schemas import CertificateRotationRequest, EnrollmentRequest
from control_plane.services import InvalidTransition


def _write_ca(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "ca.pem"
    key_path = tmp_path / "ca.key"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def test_one_time_enrollment_is_idempotent_for_same_nonce_and_csr(
    session_factory, tmp_path
) -> None:
    cert_path, key_path = _write_ca(tmp_path)
    with session_factory() as session:
        authority = EnrollmentAuthority(
            session,
            ca_certificate_path=cert_path,
            ca_private_key_path=key_path,
            public_url="https://core.example",
            certificate_lifetime_days=7,
        )
        token, _ = authority.create_token(name="test-node", pool=None, ttl_seconds=900)
        node_key = ec.generate_private_key(ec.SECP256R1())
        csr = (
            x509.CertificateSigningRequestBuilder()
            .subject_name(
                x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-node")])
            )
            .sign(node_key, hashes.SHA256())
            .public_bytes(serialization.Encoding.PEM)
            .decode()
        )
        raw = {
            "schema_version": "1.0",
            "api_version": "1.0",
            "message_id": str(uuid.uuid4()),
            "timestamp": datetime.now(UTC),
            "enrollment_token": token,
            "request_nonce": "synthetic-nonce-0001",
            "csr_pem": csr,
            "node": {
                "requested_name": "test-node",
                "node_agent_version": "0.1.0",
                "os": {"name": "linux", "version": "test", "arch": "amd64"},
            },
        }
        request = EnrollmentRequest.model_validate(raw)
        first = authority.enroll(request)
        second = authority.enroll(request)
        assert first == second
        leaf = x509.load_pem_x509_certificate(
            first["certificate"]["certificate_chain_pem"].encode()
        )
        common_name = leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0]
        assert common_name.value == str(first["node_id"])
        assert (
            leaf.public_key().public_numbers() == node_key.public_key().public_numbers()
        )

        raw["request_nonce"] = "synthetic-nonce-0002"
        with pytest.raises(InvalidTransition, match="already consumed"):
            authority.enroll(EnrollmentRequest.model_validate(raw))


def test_active_node_rotates_certificate_without_changing_identity(
    session_factory, tmp_path
) -> None:
    cert_path, key_path = _write_ca(tmp_path)
    with session_factory() as session:
        authority = EnrollmentAuthority(
            session,
            ca_certificate_path=cert_path,
            ca_private_key_path=key_path,
            public_url="https://core.example",
            certificate_lifetime_days=30,
        )
        node_key = ec.generate_private_key(ec.SECP256R1())
        csr = (
            x509.CertificateSigningRequestBuilder()
            .subject_name(
                x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-node")])
            )
            .sign(node_key, hashes.SHA256())
            .public_bytes(serialization.Encoding.PEM)
            .decode()
        )
        token, _ = authority.create_token(name="test-node", pool=None, ttl_seconds=900)
        enrolled = authority.enroll(
            EnrollmentRequest.model_validate(
                {
                    "schema_version": "1.0",
                    "api_version": "1.0",
                    "message_id": str(uuid.uuid4()),
                    "timestamp": datetime.now(UTC),
                    "enrollment_token": token,
                    "request_nonce": "synthetic-nonce-0001",
                    "csr_pem": csr,
                    "node": {
                        "requested_name": "test-node",
                        "node_agent_version": "0.1.0",
                        "os": {"name": "linux", "version": "test", "arch": "amd64"},
                    },
                }
            )
        )
        rotated = authority.rotate(
            enrolled["node_id"],
            CertificateRotationRequest(csr_pem=csr),
        )
        first = x509.load_pem_x509_certificate(
            enrolled["certificate"]["certificate_chain_pem"].encode()
        )
        second = x509.load_pem_x509_certificate(
            rotated["certificate"]["certificate_chain_pem"].encode()
        )

        assert rotated["node_id"] == enrolled["node_id"]
        assert second.serial_number != first.serial_number
        assert second.subject == first.subject
        assert (
            second.public_key().public_numbers()
            == node_key.public_key().public_numbers()
        )
