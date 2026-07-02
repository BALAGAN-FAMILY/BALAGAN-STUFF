"""
GET /sub/{token}          → base64-encoded VLESS URI bundle (subscription link)
GET /sub/{token}/qr       → PNG QR-код с URL подписки (для импорта одним сканом)
GET /healthz              → health check
"""
import base64
import io
import logging

import qrcode
import qrcode.image.pil
from fastapi import APIRouter, Request
from fastapi.responses import Response

from app.backend_client import BackendClient, BackendError, BackendUnavailableError
from app.config import get_settings
from app.uri_builder import build_vless_uri

logger = logging.getLogger(__name__)

router = APIRouter()


def _get_client(request: Request) -> BackendClient:
    return request.app.state.backend


@router.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/sub/{token}", summary="Subscription VLESS URI bundle")
async def get_subscription(token: str, request: Request) -> Response:
    """
    Возвращает base64-encoded VLESS URI bundle совместимый с v2rayNG / Shadowrocket / Hiddify.

    - 404 — токен не найден.
    - 403 — токен найден, но нет активной подписки или нод.
    - 503 — Backend недоступен.
    """
    client = _get_client(request)
    try:
        bundle = await client.get_bundle(token)
    except BackendError as exc:
        if exc.status_code == 404:
            return Response(status_code=404)
        logger.warning("Backend returned %d for token %s", exc.status_code, token)
        return Response(status_code=503)
    except BackendUnavailableError as exc:
        logger.error("Backend unavailable: %s", exc)
        return Response(status_code=503)

    if not bundle.nodes:
        return Response(status_code=403)

    uris = [build_vless_uri(node) for node in bundle.nodes]
    content = "\n".join(uris)
    body = base64.b64encode(content.encode()).decode()

    headers: dict[str, str] = {
        "profile-title": "BALAGAN VPN",
        "profile-update-interval": "4",
    }
    if bundle.expires_at:
        expire_ts = int(bundle.expires_at.timestamp())
        headers["subscription-userinfo"] = (
            f"upload=0; download=0; total=0; expire={expire_ts}"
        )

    return Response(
        content=body,
        media_type="text/plain; charset=utf-8",
        headers=headers,
    )


@router.get("/sub/{token}/qr", summary="QR-код для импорта подписки")
async def get_subscription_qr(token: str, request: Request) -> Response:
    """
    Возвращает PNG QR-код, кодирующий URL подписки.
    Пользователь сканирует QR, приложение автоматически добавляет подписку.

    - 404 — токен не найден.
    - 403 — нет активной подписки.
    - 503 — Backend недоступен.
    """
    client = _get_client(request)
    try:
        bundle = await client.get_bundle(token)
    except BackendError as exc:
        if exc.status_code == 404:
            return Response(status_code=404)
        return Response(status_code=503)
    except BackendUnavailableError:
        return Response(status_code=503)

    if not bundle.nodes:
        return Response(status_code=403)

    settings = get_settings()
    sub_url = f"{settings.public_base_url.rstrip('/')}/sub/{token}"

    img = qrcode.make(sub_url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    return Response(
        content=buf.read(),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )
