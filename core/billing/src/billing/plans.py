from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Plan

DEFAULT_PLANS = (
    ("std_m1", "Обычный · 1 месяц", "standard", 30, 200, 1),
    ("std_m3", "Обычный · 3 месяца", "standard", 90, 540, 2),
    ("std_m6", "Обычный · 6 месяцев", "standard", 180, 960, 3),
    ("reg_m1", "Регионы · 1 месяц", "regions", 30, 300, 4),
    ("reg_m3", "Регионы · 3 месяца", "regions", 90, 810, 5),
    ("reg_m6", "Регионы · 6 месяцев", "regions", 180, 1_440, 6),
)

LEGACY_PLAN_CODES = frozenset({"m1", "m3", "m12"})
RETIRED_PLAN_CODES = frozenset({"std_m12", "reg_m12"})


def seed_plans(session: Session) -> None:
    for code, name, tier, days, price, order in DEFAULT_PLANS:
        plan = session.scalar(select(Plan).where(Plan.code == code))
        if plan is None:
            plan = Plan(code=code)
            session.add(plan)
        plan.display_name = name
        plan.access_tier = tier
        plan.duration_days = days
        plan.price_rubles = price
        plan.sort_order = order
        plan.active = True
    for code in LEGACY_PLAN_CODES | RETIRED_PLAN_CODES:
        legacy = session.scalar(select(Plan).where(Plan.code == code))
        if legacy is not None:
            legacy.active = False
    session.commit()
