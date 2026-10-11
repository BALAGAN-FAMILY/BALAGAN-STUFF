from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from zoneinfo import ZoneInfo

CENT = Decimal("0.01")
TAX_RATE = Decimal("0.04")
HEADERS = [
    "Дата и время",
    "ID операции",
    "ID пользователя",
    "Тип операции",
    "Статус",
    "Сумма, ₽",
    "Удержания ЮKassa, ₽",
    "Источник",
    "Примечание",
    "Расчётный НПД 4%, ₽",
    "После удержаний и НПД, ₽",
    "Полнота удержаний",
    "ID заказа",
    "Тариф",
    "Операция заказа",
    "Скидка, ₽",
    "ID платежа",
]


class ExportError(RuntimeError):
    """Only sanitized messages may be passed here: never raw API/SQL errors."""


def money(value: dict) -> Decimal:
    try:
        if value["currency"] != "RUB":
            raise ExportError("Only RUB is supported")
        amount = Decimal(str(value["value"]))
        if not amount.is_finite() or amount < 0 or amount != amount.quantize(CENT):
            raise ExportError("Invalid monetary precision")
        return amount
    except (KeyError, TypeError, InvalidOperation) as exc:
        raise ExportError("Invalid provider money") from exc


def timestamp(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            raise ValueError("Timezone required")
        return result.astimezone(UTC)
    except (AttributeError, ValueError, TypeError) as exc:
        raise ExportError("Invalid provider timestamp") from exc


def serial_date(value: str) -> float:
    local = timestamp(value).astimezone(ZoneInfo("Europe/Moscow"))
    return (local.replace(tzinfo=None) - datetime(1899, 12, 30)).total_seconds() / 86400


def minimal_payment(payload: dict, order: dict) -> dict:
    if payload.get("id") != order["provider_payment_id"]:
        raise ExportError("Provider payment ID mismatch")
    if payload.get("test") is True:
        return {"id": payload["id"], "test": True}
    if payload.get("test") is not False:
        raise ExportError("Provider test flag is missing")
    amount = money(payload.get("amount"))
    if amount != Decimal(order["amount_rubles"]) or amount <= 0:
        raise ExportError("Provider payment amount mismatch")
    if str((payload.get("metadata") or {}).get("order_id")) != str(order["id"]):
        raise ExportError("Provider order metadata mismatch")
    status = payload.get("status")
    if status not in {"pending", "waiting_for_capture", "succeeded", "canceled"}:
        raise ExportError("Unknown provider payment status")
    if status == "succeeded" and payload.get("paid") is not True:
        raise ExportError("Succeeded payment is not paid")
    if order["has_paid_event"] and status != "succeeded":
        raise ExportError("Billing paid event disagrees with provider")
    date = (
        payload.get("captured_at")
        if status == "succeeded"
        else payload.get("created_at")
    )
    timestamp(date)
    income = payload.get("income_amount")
    fee = None if income is None else amount - money(income)
    if fee is not None and fee < 0:
        raise ExportError("Provider income exceeds payment amount")
    refunded = payload.get("refunded_amount")
    return {
        "id": payload["id"],
        "test": False,
        "status": status,
        "amount": str(amount),
        "fee": None if fee is None else str(fee),
        "date": date,
        "refunded": None if refunded is None else str(money(refunded)),
    }


def minimal_refund(payload: dict, refund_id: str, payment_id: str) -> dict:
    if payload.get("id") != refund_id or payload.get("payment_id") != payment_id:
        raise ExportError("Provider refund ID mismatch")
    if payload.get("status") != "succeeded":
        raise ExportError("Billing refund event disagrees with provider")
    amount = money(payload.get("amount"))
    if amount <= 0:
        raise ExportError("Invalid refund amount")
    timestamp(payload.get("created_at"))
    return {
        "id": refund_id,
        "payment_id": payment_id,
        "amount": str(amount),
        "date": payload["created_at"],
    }


def financial_row(order: dict, payment: dict, refund: dict | None = None) -> list:
    successful = refund is not None or payment["status"] == "succeeded"
    amount = -Decimal(refund["amount"]) if refund else Decimal(payment["amount"])
    fee = None if refund else payment["fee"]
    if not successful:
        fee = "0.00"
    tax = (
        (amount * TAX_RATE).quantize(CENT, rounding=ROUND_HALF_UP)
        if successful
        else Decimal(0)
    )
    net = None if fee is None else amount - Decimal(fee) - tax
    status = (
        "Успешно"
        if successful
        else ("Отменено" if payment["status"] == "canceled" else "Ожидает")
    )
    note = "Возврат: удержания требуют сверки отчёта" if refund else ""
    if successful and not refund and fee is None:
        note = "income_amount пока отсутствует"
    return [
        serial_date(refund["date"] if refund else payment["date"]),
        ("refund:" + refund["id"]) if refund else ("payment:" + payment["id"]),
        str(order["telegram_id"]),
        "Возврат" if refund else "Пополнение",
        status,
        float(amount),
        "" if fee is None else float(Decimal(fee)),
        "ЮKassa",
        note,
        float(tax),
        "" if net is None or not successful else float(net),
        "Неизвестно" if fee is None else "Получено",
        str(order["id"]),
        order["plan_code"],
        order["operation"],
        float(order["discount_amount_rubles"]),
        payment["id"],
    ]


def build_rows(orders: list[dict], payments: dict, refunds: dict) -> list[list]:
    rows, seen = [], set()
    for order in orders:
        payment = payments[order["provider_payment_id"]]
        if payment["test"]:
            continue
        if payment["id"] in seen:
            raise ExportError("Duplicate Billing payment ID")
        seen.add(payment["id"])
        own_refunds = [refunds[value] for value in order["refund_ids"]]
        total = sum((Decimal(r["amount"]) for r in own_refunds), Decimal(0))
        if total > Decimal(payment["amount"]):
            raise ExportError("Refunds exceed payment amount")
        if payment["refunded"] is not None and total != Decimal(payment["refunded"]):
            raise ExportError("Unreconciled provider refunds; report not published")
        rows.append(financial_row(order, payment))
        rows.extend(financial_row(order, payment, refund) for refund in own_refunds)
    rows.sort(key=lambda row: (row[0], row[1]))
    if len({row[1] for row in rows}) != len(rows):
        raise ExportError("Duplicate operation ID")
    return rows
