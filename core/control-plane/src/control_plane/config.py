from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BALAGAN_CORE_",
        env_file=".env",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://balagan@127.0.0.1/balagan"
    public_url: str = "https://core.example"
    admin_api_key: SecretStr | None = None
    trusted_node_header: str = "x-balagan-node-id"
    heartbeat_interval_seconds: int = Field(default=20, ge=5)
    offline_after_seconds: int = Field(default=90, ge=15)
    reconcile_interval_seconds: int = Field(default=21_600, ge=1)
    entitlement_scan_interval_seconds: int = Field(default=30, ge=5)
    command_deadline_seconds: int = Field(default=3_600, ge=30)
    client_config_fernet_key: SecretStr | None = None
    background_workers: bool = True
    ca_certificate_path: Path | None = None
    ca_private_key_path: Path | None = None
    certificate_lifetime_days: int = Field(default=7, ge=1, le=30)


@lru_cache
def get_settings() -> Settings:
    return Settings()
