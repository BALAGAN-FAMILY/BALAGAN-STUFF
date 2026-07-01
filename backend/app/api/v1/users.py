from fastapi import APIRouter

from app.api.schemas import UserCreateRequest, UserResponse
from app.api.service_deps import UserServiceDep

router = APIRouter(prefix="/users")


@router.post("", response_model=UserResponse, status_code=201)
async def upsert_user(
    payload: UserCreateRequest,
    user_service: UserServiceDep,
) -> object:
    return await user_service.upsert(
        telegram_id=payload.telegram_id,
        username=payload.username,
        full_name=payload.full_name,
    )


@router.get("/{telegram_id}", response_model=UserResponse)
async def get_user(
    telegram_id: int,
    user_service: UserServiceDep,
) -> object:
    return await user_service.get_by_telegram_id_or_raise(telegram_id)
