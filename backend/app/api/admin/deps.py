"""Dependency: проверка X-Admin-Key заголовка для admin-роутера."""
import secrets

from fastapi import Header, HTTPException, status

from app.config import get_settings


async def require_admin_key(x_admin_key: str = Header(..., alias="X-Admin-Key")) -> None:
    settings = get_settings()
    if not settings.admin_api_key:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="admin not configured")
    if not secrets.compare_digest(x_admin_key, settings.admin_api_key):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid admin key")
