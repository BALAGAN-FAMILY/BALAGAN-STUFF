from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    internal_http_timeout_seconds: float = Field(
        default=5.0,
        alias="INTERNAL_HTTP_TIMEOUT_SECONDS",
    )

    core_api_host: str = Field(default="0.0.0.0", alias="CORE_API_HOST")
    core_api_port: int = Field(default=8000, alias="CORE_API_PORT")
    subscriptions_api_host: str = Field(default="0.0.0.0", alias="SUBSCRIPTIONS_API_HOST")
    subscriptions_api_port: int = Field(default=8001, alias="SUBSCRIPTIONS_API_PORT")
    telegram_bot_host: str = Field(default="0.0.0.0", alias="TELEGRAM_BOT_HOST")
    telegram_bot_port: int = Field(default=8002, alias="TELEGRAM_BOT_PORT")
    provisioner_host: str = Field(default="0.0.0.0", alias="PROVISIONER_HOST")
    provisioner_port: int = Field(default=8003, alias="PROVISIONER_PORT")

    core_api_internal_url: str = Field(
        default="http://core-api:8000",
        alias="CORE_API_INTERNAL_URL",
    )
    subscriptions_api_internal_url: str = Field(
        default="http://subscriptions-api:8001",
        alias="SUBSCRIPTIONS_API_INTERNAL_URL",
    )
    telegram_bot_internal_url: str = Field(
        default="http://telegram-bot:8002",
        alias="TELEGRAM_BOT_INTERNAL_URL",
    )
    provisioner_internal_url: str = Field(
        default="http://provisioner:8003",
        alias="PROVISIONER_INTERNAL_URL",
    )
    postgres_host: str = Field(default="postgres", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    postgres_db: str = Field(default="balagan", alias="POSTGRES_DB")
    postgres_user: str = Field(default="balagan", alias="POSTGRES_USER")
    postgres_password: str = Field(default="change-me", alias="POSTGRES_PASSWORD")
    database_url: str = Field(
        default="postgresql+psycopg://balagan:change-me@postgres:5432/balagan",
        alias="DATABASE_URL",
    )
    test_database_url: str = Field(
        default="postgresql+psycopg://balagan:change-me@postgres:5432/balagan_test",
        alias="TEST_DATABASE_URL",
    )
    postgres_internal_url: str = Field(
        default="postgresql://balagan:change-me@postgres:5432/balagan",
        alias="POSTGRES_INTERNAL_URL",
    )
    redis_internal_url: str = Field(
        default="redis://redis:6379/0",
        alias="REDIS_INTERNAL_URL",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
