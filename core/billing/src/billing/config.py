from functools import lru_cache

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BALAGAN_BILLING_", env_file=".env", extra="ignore"
    )

    app_env: str = "production"
    database_url: str = "postgresql+psycopg://balagan_billing@127.0.0.1/balagan_billing"
    public_url: str = "https://core.example/billing"
    service_api_key: SecretStr
    provider: str = "test"
    test_signing_key: SecretStr | None = None
    test_payer_ids: list[int] = Field(default_factory=list)
    yookassa_shop_id: str | None = None
    yookassa_secret_key: SecretStr | None = None
    yookassa_return_url: str = "https://t.me/balagan_vpn_bot"
    yookassa_api_url: str = "https://api.yookassa.ru/v3"
    payment_poll_seconds: float = Field(default=10, ge=2, le=300)
    core_url: str = "http://127.0.0.1:8080"
    core_admin_key: SecretStr
    worker_interval_seconds: float = Field(default=1.0, ge=0.2, le=60)

    @model_validator(mode="after")
    def validate_provider(self) -> "Settings":
        if self.provider not in {"test", "yookassa", "robokassa"}:
            raise ValueError("unsupported payment provider")
        if self.provider == "test":
            if self.app_env != "test":
                raise ValueError("test provider is forbidden outside APP_ENV=test")
            if self.test_signing_key is None:
                raise ValueError("test signing key is required")
        if self.provider == "yookassa":
            if not self.yookassa_shop_id or self.yookassa_secret_key is None:
                raise ValueError("YooKassa credentials are required")
            if not self.yookassa_shop_id.isdecimal():
                raise ValueError("YooKassa shop id must be numeric")
        if self.provider == "robokassa":
            raise ValueError("Robokassa provider adapter is not configured")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
