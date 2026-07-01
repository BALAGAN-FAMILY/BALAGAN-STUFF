from hashlib import md5
from urllib.parse import urlencode

from app.domain.exceptions import InvalidWebhookSignatureError

ROBOKASSA_INVOICE_URL = "https://auth.robokassa.ru/Merchant/Index.aspx"


def format_out_sum(amount_kopecks: int) -> str:
    return f"{amount_kopecks / 100:.2f}"


def build_invoice_url(
    *,
    merchant_login: str,
    password1: str,
    inv_id: int,
    amount_kopecks: int,
    description: str,
    test_mode: bool = True,
) -> str:
    out_sum = format_out_sum(amount_kopecks)
    signature = md5(
        f"{merchant_login}:{out_sum}:{inv_id}:{password1}".encode()
    ).hexdigest().upper()
    params: dict[str, str | int] = {
        "MerchantLogin": merchant_login,
        "OutSum": out_sum,
        "InvId": inv_id,
        "Description": description,
        "SignatureValue": signature,
        "Culture": "ru",
        "Encoding": "utf-8",
    }
    if test_mode:
        params["IsTest"] = 1
    return f"{ROBOKASSA_INVOICE_URL}?{urlencode(params)}"


def verify_webhook_signature(
    *,
    out_sum: str,
    inv_id: int,
    signature: str,
    password2: str,
) -> None:
    expected = md5(f"{out_sum}:{inv_id}:{password2}".encode()).hexdigest().upper()
    if expected != signature.upper():
        raise InvalidWebhookSignatureError("invalid Robokassa webhook signature")
