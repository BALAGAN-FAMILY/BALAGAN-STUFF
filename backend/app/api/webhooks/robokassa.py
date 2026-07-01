from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError

from app.api.schemas import RobokassaWebhookRequest
from app.api.service_deps import PaymentServiceDep

router = APIRouter(prefix="/webhooks")


@router.post("/robokassa", response_class=PlainTextResponse)
async def robokassa_webhook(
    request: Request,
    payment_service: PaymentServiceDep,
) -> PlainTextResponse:
    payload = await _parse_payload(request)
    result = await payment_service.process_robokassa_webhook(
        out_sum=payload.out_sum,
        inv_id=payload.inv_id,
        signature=payload.signature,
        raw_payload=payload.model_dump(by_alias=True),
    )
    return PlainTextResponse(result)


async def _parse_payload(request: Request) -> RobokassaWebhookRequest:
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        raw = await request.json()
    else:
        body = (await request.body()).decode()
        parsed = parse_qs(body, keep_blank_values=True)
        raw = {key: values[-1] for key, values in parsed.items()}

    try:
        return RobokassaWebhookRequest.model_validate(raw)
    except ValidationError as exc:
        from fastapi.exceptions import RequestValidationError

        raise RequestValidationError(exc.errors()) from exc
