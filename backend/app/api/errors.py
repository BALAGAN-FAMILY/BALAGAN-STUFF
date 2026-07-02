from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.schemas import ErrorEnvelope, ErrorResponse
from app.domain.exceptions import (
    BalaganError,
    InvalidWebhookSignatureError,
    JobNotFoundError,
    NoActiveSubscriptionError,
    PaymentNotFoundError,
    PlanNotFoundError,
    UserBannedError,
    UserNotFoundError,
    VpnClientNotFoundError,
)

_DOMAIN_ERROR_STATUS: dict[type[BalaganError], tuple[int, str]] = {
    UserNotFoundError: (status.HTTP_404_NOT_FOUND, "user_not_found"),
    PlanNotFoundError: (status.HTTP_404_NOT_FOUND, "plan_not_found"),
    NoActiveSubscriptionError: (status.HTTP_404_NOT_FOUND, "no_active_subscription"),
    PaymentNotFoundError: (status.HTTP_404_NOT_FOUND, "payment_not_found"),
    JobNotFoundError: (status.HTTP_404_NOT_FOUND, "job_not_found"),
    VpnClientNotFoundError: (status.HTTP_404_NOT_FOUND, "vpn_client_not_found"),
    UserBannedError: (status.HTTP_403_FORBIDDEN, "user_banned"),
    InvalidWebhookSignatureError: (
        status.HTTP_400_BAD_REQUEST,
        "invalid_webhook_signature",
    ),
}


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    body = ErrorEnvelope(error=ErrorResponse(code=code, message=message))
    return JSONResponse(status_code=status_code, content=body.model_dump())


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(BalaganError)
    async def domain_error_handler(
        request: Request,
        exc: BalaganError,
    ) -> JSONResponse:
        status_code, code = _DOMAIN_ERROR_STATUS.get(
            type(exc),
            (status.HTTP_400_BAD_REQUEST, "domain_error"),
        )
        return _error_response(status_code, code, str(exc))

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "validation_error",
            "request validation failed",
        )
