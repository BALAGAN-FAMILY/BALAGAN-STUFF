from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


@dataclass(frozen=True, slots=True)
class StoredIdentity:
    node_id: str
    certificate_pem: str
    not_after: datetime


class IdentityStore:
    def __init__(self, private_key_path: Path, certificate_path: Path) -> None:
        self.private_key_path = private_key_path
        self.certificate_path = certificate_path

    def create_csr(self, requested_name: str) -> str:
        self.private_key_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.private_key_path.exists():
            private_key = serialization.load_pem_private_key(
                self.private_key_path.read_bytes(), password=None
            )
        else:
            private_key = ec.generate_private_key(ec.SECP256R1())
            pem = private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
            _atomic_write(self.private_key_path, pem, 0o600)

        csr = (
            x509.CertificateSigningRequestBuilder()
            .subject_name(
                x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, requested_name)])
            )
            .sign(private_key, hashes.SHA256())
        )
        return csr.public_bytes(serialization.Encoding.PEM).decode()

    def save_certificate(self, certificate_chain_pem: str) -> None:
        certificate = x509.load_pem_x509_certificate(certificate_chain_pem.encode())
        private_key = serialization.load_pem_private_key(
            self.private_key_path.read_bytes(), password=None
        )
        if (
            certificate.public_key().public_numbers()
            != private_key.public_key().public_numbers()
        ):
            raise ValueError("certificate does not match locally generated private key")
        _atomic_write(self.certificate_path, certificate_chain_pem.encode(), 0o600)

    def certificate_not_after(self) -> datetime:
        certificate = x509.load_pem_x509_certificate(self.certificate_path.read_bytes())
        not_after = certificate.not_valid_after_utc
        return not_after.astimezone(UTC)


def _atomic_write(path: Path, content: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}."
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary_path, mode)
        os.replace(temporary_path, path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
