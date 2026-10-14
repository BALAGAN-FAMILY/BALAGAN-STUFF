from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Plan

DEVICE_PRICES = {
    "standard": {
        2: (160, 430, 760),
        5: (290, 790, 1_390),
        10: (450, 1_240, 2_210),
    },
    "regions": {
        2: (240, 650, 1_140),
        5: (450, 1_190, 2_090),
        10: (690, 1_860, 3_290),
    },
}
LEGACY_RENEWAL_PLANS = (
    ("std_m1", "Обычный · 1 месяц · старая цена", "standard", 30, 200, 5),
    ("std_m3", "Обычный · 3 месяца · старая цена", "standard", 90, 540, 5),
    ("std_m6", "Обычный · 6 месяцев · старая цена", "standard", 180, 960, 5),
    ("reg_m1", "Регионы · 1 месяц · старая цена", "regions", 30, 300, 5),
    ("reg_m3", "Регионы · 3 месяца · старая цена", "regions", 90, 810, 5),
    ("reg_m6", "Регионы · 6 месяцев · старая цена", "regions", 180, 1_440, 5),
)

DEFAULT_PLANS = tuple(
    (
        f"{'std' if tier == 'standard' else 'reg'}_d{devices}_m{months}",
        f"{'Обычный' if tier == 'standard' else 'Регионы'} · "
        f"{months} мес. · {devices} уст.",
        tier,
        months * 30,
        price,
        devices,
        100 * (tier == "regions") + 10 * months + devices,
    )
    for tier, matrix in DEVICE_PRICES.items()
    for devices, prices in matrix.items()
    for months, price in zip((1, 3, 6), prices, strict=True)
)

LEGACY_PLAN_CODES = frozenset({"m1", "m3", "m12"})
RETIRED_PLAN_CODES = frozenset({"std_m12", "reg_m12"})


def seed_plans(session: Session) -> None:
    for code, name, tier, days, price, devices, order in DEFAULT_PLANS:
        plan = session.scalar(select(Plan).where(Plan.code == code))
        if plan is None:
            plan = Plan(code=code)
            session.add(plan)
        plan.display_name = name
        plan.access_tier = tier
        plan.duration_days = days
        plan.price_rubles = price
        plan.device_limit = devices
        plan.renewal_only = False
        plan.sort_order = order
        plan.active = True
    for order, (code, name, tier, days, price, devices) in enumerate(
        LEGACY_RENEWAL_PLANS, start=1
    ):
        plan = session.scalar(select(Plan).where(Plan.code == code))
        if plan is None:
            plan = Plan(code=code)
            session.add(plan)
        plan.display_name = name
        plan.access_tier = tier
        plan.duration_days = days
        plan.price_rubles = price
        plan.device_limit = devices
        plan.renewal_only = True
        plan.sort_order = 1_000 + order
        plan.active = True
    for code in LEGACY_PLAN_CODES | RETIRED_PLAN_CODES:
        legacy = session.scalar(select(Plan).where(Plan.code == code))
        if legacy is not None:
            legacy.active = False
            legacy.renewal_only = True
    session.commit()
