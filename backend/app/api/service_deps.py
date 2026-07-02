from typing import Annotated

from fastapi import Depends

from app.api.deps import SessionDep, SettingsDep
from app.services.admin_service import AdminService
from app.services.payment_service import PaymentService
from app.services.plan_service import PlanService
from app.services.provisioning_service import ProvisioningService
from app.services.subscription_service import SubscriptionService
from app.services.token_service import TokenService
from app.services.user_service import UserService


def get_user_service(session: SessionDep) -> UserService:
    return UserService(session)


def get_plan_service(session: SessionDep) -> PlanService:
    return PlanService(session)


def get_subscription_service(session: SessionDep) -> SubscriptionService:
    return SubscriptionService(session)


def get_token_service(session: SessionDep) -> TokenService:
    return TokenService(session)


def get_payment_service(session: SessionDep, settings: SettingsDep) -> PaymentService:
    return PaymentService(session, settings=settings)


def get_provisioning_service(session: SessionDep) -> ProvisioningService:
    return ProvisioningService(session)


def get_admin_service(session: SessionDep) -> AdminService:
    return AdminService(session)


UserServiceDep = Annotated[UserService, Depends(get_user_service)]
PlanServiceDep = Annotated[PlanService, Depends(get_plan_service)]
SubscriptionServiceDep = Annotated[
    SubscriptionService,
    Depends(get_subscription_service),
]
TokenServiceDep = Annotated[TokenService, Depends(get_token_service)]
PaymentServiceDep = Annotated[PaymentService, Depends(get_payment_service)]
ProvisioningServiceDep = Annotated[ProvisioningService, Depends(get_provisioning_service)]
AdminServiceDep = Annotated[AdminService, Depends(get_admin_service)]
