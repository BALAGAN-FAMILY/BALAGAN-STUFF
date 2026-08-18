from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BALAGAN_BOT_", env_file=".env", extra="ignore"
    )

    token: SecretStr
    billing_url: str = "http://127.0.0.1:8090"
    billing_service_key: SecretStr
    admin_ids: list[int] = Field(default_factory=list)
    support_url: str = "https://t.me/balagan_support"
    terms_url: str = "https://example.com/terms"
    notification_poll_seconds: float = Field(default=2, ge=0.5, le=60)
    ui_state_path: str = "/var/lib/balagan-telegram-bot/ui-state.sqlite3"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
