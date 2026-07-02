from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    backend_url: str = "http://backend:8000"
    poll_interval_seconds: int = 5
    reconcile_interval_seconds: int = 1800  # 30 min

    # 3x-ui panel credentials (shared across all nodes)
    panel_username: str = "admin"
    panel_password: str

    log_level: str = "INFO"
    app_env: str = "production"


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
