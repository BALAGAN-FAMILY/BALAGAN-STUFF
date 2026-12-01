from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BALAGAN_FAMILY_BOT_", env_file=".env", extra="ignore"
    )

    token: SecretStr
    core_api_key: SecretStr
    core_url: str = "http://core:8080"
    admin_ids: str
    state_path: Path = Path("/var/lib/family-bot/ui.sqlite3")
    rotation_poll_interval: float = Field(default=10, ge=1, le=300)
    rotation_source_name: str = Field(
        default="neth1", pattern=r"^[a-z0-9][a-z0-9.-]{2,62}$"
    )

    @field_validator("token", "core_api_key")
    @classmethod
    def nonempty_secret(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value():
            raise ValueError("secret must not be empty")
        return value

    @property
    def allowed_admin_ids(self) -> frozenset[int]:
        try:
            values = frozenset(int(part.strip()) for part in self.admin_ids.split(","))
        except ValueError as exc:
            raise ValueError("admin_ids must be comma-separated Telegram IDs") from exc
        if not values or any(value <= 0 for value in values):
            raise ValueError("at least one positive admin ID is required")
        return values


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
