from fastapi import APIRouter

from app.api.schemas import PaymentInitiateRequest, PaymentInitiateResponse
from app.api.service_deps import PaymentServiceDep

router = APIRouter(prefix="/payments")


@router.post("/initiate", response_model=PaymentInitiateResponse)
async def initiate_payment(
    payload: PaymentInitiateRequest,
    payment_service: PaymentServiceDep,
) -> dict[str, object]:
    return await payment_service.initiate(
        telegram_id=payload.telegram_id,
        plan_code=payload.plan_code,
    )
