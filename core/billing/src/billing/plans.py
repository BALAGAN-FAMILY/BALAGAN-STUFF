from sqlalchemy.orm import Session

from .models import Plan

DEFAULT_PLANS = (
    ("m1", "1 месяц", 30, 20_000, 1),
    ("m3", "3 месяца", 90, 45_000, 2),
    ("m12", "12 месяцев", 365, 150_000, 3),
)


def seed_plans(session: Session) -> None:
    for code, name, days, price, order in DEFAULT_PLANS:
        if session.get(Plan, code) is None:
            session.add(
                Plan(
                    code=code,
                    display_name=name,
                    duration_days=days,
                    price_kopecks=price,
                    sort_order=order,
                )
            )
    session.commit()
