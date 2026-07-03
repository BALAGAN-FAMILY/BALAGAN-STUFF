from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    bot_token: str
    backend_url: str = "http://backend:8000"
    sub_hub_url: str = "http://sub_hub:2097"
    admin_api_key: str = ""
    admin_ids: list[int] = []

    support_url: str = "https://t.me/balagan_support"

    app_env: str = "production"
    log_level: str = "INFO"


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()  # type: ignore[call-arg]
    return _settings
