from fastapi import APIRouter

from app.api.schemas import PlanResponse
from app.api.service_deps import PlanServiceDep

router = APIRouter(prefix="/plans")


@router.get("", response_model=list[PlanResponse])
async def list_plans(plan_service: PlanServiceDep) -> list[object]:
    return await plan_service.list_active()
