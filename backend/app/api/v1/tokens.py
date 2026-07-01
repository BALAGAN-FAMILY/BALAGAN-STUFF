from fastapi import APIRouter

from app.api.schemas import TokenResponse
from app.api.service_deps import TokenServiceDep, UserServiceDep

router = APIRouter()


@router.get("/users/{telegram_id}/token", response_model=TokenResponse)
async def get_user_token(
    telegram_id: int,
    user_service: UserServiceDep,
    token_service: TokenServiceDep,
) -> TokenResponse:
    user = await user_service.get_by_telegram_id_or_raise(telegram_id)
    token = await token_service.get_or_create(user.id)
    return TokenResponse(token=token.token)


@router.post("/users/{telegram_id}/token/reissue", response_model=TokenResponse)
async def reissue_user_token(
    telegram_id: int,
    user_service: UserServiceDep,
    token_service: TokenServiceDep,
) -> TokenResponse:
    user = await user_service.get_by_telegram_id_or_raise(telegram_id)
    token = await token_service.revoke_and_reissue(user.id)
    return TokenResponse(token=token.token)


@router.get(
    "/tokens/{telegram_id}",
    response_model=TokenResponse,
    include_in_schema=False,
)
async def get_token_alias(
    telegram_id: int,
    user_service: UserServiceDep,
    token_service: TokenServiceDep,
) -> TokenResponse:
    return await get_user_token(
        telegram_id=telegram_id,
        user_service=user_service,
        token_service=token_service,
    )
