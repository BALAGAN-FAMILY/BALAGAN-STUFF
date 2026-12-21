from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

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
    subscription_public_url: str | None = None
    subscription_replica_node_name: str | None = None
    subscription_optional_node_names: list[str] = Field(default_factory=list)
    subscription_replica_interval_seconds: int = Field(default=60, ge=5, le=60)
    subscription_traffic_sync_interval_seconds: int = Field(default=900, ge=60)
    replica_command_retention_days: int = Field(default=7, ge=1)
    subscription_profile_title: str = Field(default="BALAGAN VPN", max_length=25)
    subscription_country_flag: str = "🇳🇱"
    subscription_country_name: str = "Нидерланды"
    subscription_node_countries: dict[str, dict[str, str]] = Field(default_factory=dict)
    subscription_whitelist_profiles: str = "xhttp-cdn"
    subscription_update_interval_hours: int = Field(default=1, ge=1)
    subscription_support_url: str | None = "https://t.me/balagan_vpn_bot"
    subscription_web_page_url: str | None = "https://t.me/balagan_vpn_bot"
    subscription_announcement: str | None = Field(
        default="⚡ Управление подпиской: @balagan_vpn_bot", max_length=200
    )
    subscription_routing_enabled: bool = True
    subscription_routing_profile_name: str = "BALAGAN · РФ напрямую"
    subscription_geoip_url: str = (
        "https://github.com/Loyalsoldier/v2ray-rules-dat/"
        "releases/latest/download/geoip.dat"
    )
    subscription_geosite_url: str = (
        "https://github.com/Loyalsoldier/v2ray-rules-dat/"
        "releases/latest/download/geosite.dat"
    )
    admin_api_key: SecretStr | None = None
    family_api_key: SecretStr | None = None
    node_rotation_admin_ids: list[
        Annotated[int, Field(strict=True, gt=0, lt=2**63)]
    ] = Field(default_factory=list)
    node_rotation_source_names: list[
        Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9.-]{2,62}$")]
    ] = Field(default_factory=lambda: ["neth1"])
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
    certificate_lifetime_days: int = Field(default=30, ge=1, le=30)


@lru_cache
def get_settings() -> Settings:
    return Settings()
