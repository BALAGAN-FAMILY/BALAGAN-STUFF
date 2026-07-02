from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    backend_internal_url: str = "http://backend:8000"
    public_base_url: str = "http://localhost:2097"

    host: str = "0.0.0.0"
    port: int = 2097
    log_level: str = "INFO"
    app_env: str = "production"


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
