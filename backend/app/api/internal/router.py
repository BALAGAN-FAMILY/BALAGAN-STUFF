from fastapi import APIRouter

from app.api.internal import provisioner, sub_hub

router = APIRouter(prefix="/internal/v1")

router.include_router(provisioner.router, tags=["internal-provisioner"])
router.include_router(sub_hub.router, tags=["internal-sub-hub"])
