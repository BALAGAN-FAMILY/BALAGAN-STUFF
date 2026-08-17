from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken


class ConfigCipherError(RuntimeError):
    pass


class ConfigCipher:
    prefix = "fernet:v1:"

    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode())
        except (TypeError, ValueError) as exc:
            raise ConfigCipherError("client config encryption key is invalid") from exc

    def encrypt(self, plaintext: str) -> str:
        return self.prefix + self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext.startswith(self.prefix):
            raise ConfigCipherError("client config ciphertext has an unknown version")
        try:
            token = ciphertext.removeprefix(self.prefix).encode()
            return self._fernet.decrypt(token).decode()
        except InvalidToken as exc:
            raise ConfigCipherError(
                "client config ciphertext authentication failed"
            ) from exc
