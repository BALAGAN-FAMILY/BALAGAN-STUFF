import copy
from decimal import Decimal
from types import SimpleNamespace

import pytest
import requests
from google.auth.exceptions import RefreshError, TransportError

from finance_exporter import cli
from finance_exporter.data import (
    HEADERS,
    ExportError,
    build_rows,
    minimal_payment,
    minimal_refund,
    money,
    serial_date,
)
from finance_exporter.runtime import (
    Cache,
    Http,
    Sheets,
    YooKassa,
    cell,
    enrich,
    read_orders,
    refresh_google,
    singleton,
)
from finance_exporter.template import ownership_request, prepare_requests


@pytest.fixture
def order():
    return {
        "id": 12,
        "provider_payment_id": "payment-12",
        "amount_rubles": 599,
        "currency": "RUB",
        "plan_code": "1m",
        "operation": "renew",
        "discount_amount_rubles": 100,
        "telegram_id": 1234567890123,
        "has_paid_event": True,
        "refund_ids": [],
    }


@pytest.fixture
def payload():
    return {
        "id": "payment-12",
        "test": False,
        "status": "succeeded",
        "paid": True,
        "amount": {"currency": "RUB", "value": "599.00"},
        "income_amount": {"currency": "RUB", "value": "570.00"},
        "metadata": {"order_id": "12"},
        "captured_at": "2026-10-10T21:30:00Z",
        "created_at": "2026-10-10T21:29:00Z",
        "refunded_amount": {"currency": "RUB", "value": "0.00"},
        "payment_method": {"card": {"secret": "must not be cached"}},
    }


def rows_for(order, payload):
    payment = minimal_payment(payload, order)
    return build_rows([order], {payment["id"]: payment}, {})


def test_discounted_renewal_actual_fee_and_tax(order, payload):
    row = rows_for(order, payload)[0]
    assert row[5:7] == [599.0, 29.0]
    assert row[9:12] == [23.96, 546.04, "Получено"]
    assert row[2] == "1234567890123"
    assert row[14:16] == ["renew", 100.0]
    assert len(row) == len(HEADERS)


def test_money_has_kopecks_without_float_math():
    assert money({"currency": "RUB", "value": "10.01"}) == Decimal("10.01")


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-1", "1.001", "garbage"])
def test_invalid_money(value):
    with pytest.raises(ExportError):
        money({"currency": "RUB", "value": value})


def test_currency_rejected():
    with pytest.raises(ExportError):
        money({"currency": "USD", "value": "1.00"})


def test_missing_fee_is_not_zero(order, payload):
    del payload["income_amount"]
    row = rows_for(order, payload)[0]
    assert row[6] == row[10] == ""
    assert row[11] == "Неизвестно"
    assert row[9] == 23.96


def test_cache_drops_personal_payload(order, payload):
    payment = minimal_payment(payload, order)
    assert "payment_method" not in payment
    assert "metadata" not in payment


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "another"},
        {"metadata": {"order_id": "13"}},
        {"metadata": {}},
        {"amount": {"value": "600.00", "currency": "RUB"}},
        {"paid": False},
        {"income_amount": {"value": "600.00", "currency": "RUB"}},
        {"test": None},
        {"status": "unknown"},
        {"captured_at": "2026-10-10"},
    ],
)
def test_provider_mismatches_rejected(order, payload, changes):
    payload.update(changes)
    with pytest.raises(ExportError):
        minimal_payment(payload, order)


def test_test_payment_excluded(order, payload):
    payload["test"] = True
    assert rows_for(order, payload) == []


@pytest.mark.parametrize("status", ["pending", "waiting_for_capture", "canceled"])
def test_unpaid_has_no_tax_or_income(order, payload, status):
    order["has_paid_event"] = False
    payload.update(status=status, paid=False)
    row = rows_for(order, payload)[0]
    assert row[9] == 0
    assert row[10] == ""
    assert row[4] != "Успешно"


def test_paid_event_never_silently_disappears(order, payload):
    payload.update(status="pending", paid=False)
    with pytest.raises(ExportError):
        rows_for(order, payload)


def test_moscow_midnight():
    assert serial_date("2026-10-10T21:30:00Z") == pytest.approx(46306 + 0.5 / 24)
    with pytest.raises(ExportError):
        serial_date("2026-10-10T00:00:00")


def test_partial_refunds_once_negative_tax_and_fee_unknown(order, payload):
    order["refund_ids"] = ["refund-1", "refund-2"]
    payload["refunded_amount"]["value"] = "150.00"
    payment = minimal_payment(payload, order)
    refunds = {}
    for i, amount in [(1, "100.00"), (2, "50.00")]:
        rid = f"refund-{i}"
        refunds[rid] = minimal_refund(
            {
                "id": rid,
                "payment_id": "payment-12",
                "status": "succeeded",
                "amount": {"currency": "RUB", "value": amount},
                "created_at": "2026-10-12T12:00:00Z",
            },
            rid,
            "payment-12",
        )
    rows = build_rows([order], {payment["id"]: payment}, refunds)
    assert len(rows) == 3
    assert sum(r[5] for r in rows) == 449
    assert sum(r[9] for r in rows) == pytest.approx(17.96)
    assert rows[-1][6] == ""
    assert rows[-1][11] == "Неизвестно"
    assert rows == build_rows([order], {payment["id"]: payment}, refunds)


def test_refund_not_in_billing_blocks_publish(order, payload):
    payload["refunded_amount"]["value"] = "1.00"
    with pytest.raises(ExportError, match="Unreconciled"):
        rows_for(order, payload)


def test_duplicate_orders_rejected(order, payload):
    payment = minimal_payment(payload, order)
    with pytest.raises(ExportError, match="Duplicate"):
        build_rows([order, order], {payment["id"]: payment}, {})


def test_refund_wrong_payment_rejected():
    with pytest.raises(ExportError):
        minimal_refund({"id": "r", "payment_id": "other"}, "r", "payment-12")


def test_cache_reuses_history(tmp_path, order, payload):
    calls = []
    provider = SimpleNamespace(
        get=lambda kind, identifier: calls.append(kind) or payload
    )
    cache = Cache(tmp_path / "cache.db")
    first = enrich([order], provider, cache)
    second = enrich([order], provider, cache)
    cache.close()
    assert first == second
    assert calls == ["payments"]


def test_cache_pending_invalidated_by_paid_event(tmp_path, order, payload):
    cache = Cache(tmp_path / "cache.db")
    pending_order = {**order, "has_paid_event": False}
    pending = {**payload, "status": "pending", "paid": False}
    cache.put("payment:payment-12", minimal_payment(pending, pending_order))
    provider = SimpleNamespace(get=lambda *args: payload)
    payments, _ = enrich([order], provider, cache)
    cache.close()
    assert payments["payment-12"]["status"] == "succeeded"


def test_singleton_lock(tmp_path):
    with singleton(tmp_path / "lock"):
        with pytest.raises(ExportError):
            with singleton(tmp_path / "lock"):
                pass
    with singleton(tmp_path / "lock"):
        pass


def test_http_failures_sanitized_and_bounded(monkeypatch):
    monkeypatch.setattr("finance_exporter.runtime.time.sleep", lambda *_: None)
    calls = []

    def fail(*args, **kwargs):
        calls.append(kwargs)
        raise requests.ConnectionError("secret-key=NEVER-PRINT")

    http = Http(SimpleNamespace(request=fail), budget=3)
    with pytest.raises(ExportError, match="network failure") as caught:
        http.request("GET", "https://example.invalid")
    assert "NEVER-PRINT" not in str(caught.value)
    assert len(calls) == 3
    assert calls[0]["allow_redirects"] is False


def test_yookassa_only_get_allowed():
    calls = []
    http = SimpleNamespace(request=lambda *args, **kwargs: calls.append(args) or {})
    provider = YooKassa("shop", "secret", http)
    provider.get("payments", "payment-12")
    assert calls[0][0] == "GET"
    with pytest.raises(ExportError):
        provider.get("payments", "../../refunds")
    with pytest.raises(ExportError):
        provider.get("capture", "payment-12")


def sheets_client(managed=True):
    instance = Sheets.__new__(Sheets)
    instance.base = "https://sheets.googleapis.com/v4/spreadsheets/example"
    instance.headers = {}
    meta = {
        "properties": {"timeZone": "Europe/Moscow"},
        "sheets": [
            {
                "properties": {
                    "title": title,
                    "sheetId": i,
                    "gridProperties": {"rowCount": 1000},
                }
            }
            for title, i in [("Пополнения", 1), ("Дашборд", 2)]
        ],
        "developerMetadata": [
            {
                "metadataKey": "balagan_finance_schema",
                "metadataValue": "1",
                "location": {"sheetId": 1},
            }
        ]
        if managed
        else [],
    }
    if managed == "sheet":
        meta["sheets"][0]["developerMetadata"] = meta.pop("developerMetadata")
    calls = []
    stored_rows = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if "A5:Q5" in url:
            return {"values": [HEADERS]}
        if method == "POST":
            for item in kwargs["json"]["requests"]:
                update = item.get("updateCells", {})
                if update.get("range", {}).get("sheetId") == 1:
                    stored_rows[:] = [
                        [
                            next(
                                iter(
                                    c.get(
                                        "userEnteredValue", {"stringValue": ""}
                                    ).values()
                                )
                            )
                            for c in row["values"]
                        ]
                        for row in update["rows"]
                    ]
            return {}
        return {"values": stored_rows}

    instance.http = SimpleNamespace(request=request)
    instance.metadata = lambda: copy.deepcopy(meta)
    return instance, calls


def test_sheet_refuses_unknown_destination():
    sheets, calls = sheets_client(False)
    with pytest.raises(ExportError, match="not initialized"):
        sheets.publish([], 1)
    assert not calls


def test_sheet_scoped_ownership_marker_is_recognized():
    sheets, calls = sheets_client("sheet")
    sheets.publish([], 46305)
    assert any(call[0] == "POST" for call in calls)


def test_snapshot_atomic_not_append_and_does_not_touch_expenses(order, payload):
    sheets, calls = sheets_client()
    rows = rows_for(order, payload)
    sheets.publish(rows, 46305)
    batch = [c for c in calls if c[0] == "POST"][-1][2]["json"]["requests"]
    assert len(batch) == 3
    assert "updateCells" in batch[0]
    assert batch[1]["repeatCell"]["range"]["startRowIndex"] == 6
    assert all("appendCells" not in req for req in batch)
    first = copy.deepcopy(batch)
    sheets.publish(rows, 46305)
    assert [c for c in calls if c[0] == "POST"][-1][2]["json"]["requests"] == first


def test_formula_injection_is_literal():
    assert cell('=IMPORTDATA("https://example.invalid")')[
        "userEnteredValue"
    ].keys() == {"stringValue"}


def test_dry_run_does_not_publish_or_notify(tmp_path, monkeypatch, order, payload):
    writes = []
    monkeypatch.setattr(cli, "read_orders", lambda *_: [order])
    monkeypatch.setattr(
        cli, "enrich", lambda *_: ({"payment-12": minimal_payment(payload, order)}, {})
    )
    monkeypatch.setattr(cli, "YooKassa", lambda *_: None)
    monkeypatch.setattr(
        cli,
        "Sheets",
        lambda *_: SimpleNamespace(
            metadata=lambda: {}, publish=lambda *_: writes.append(1)
        ),
    )
    monkeypatch.setattr(cli, "notify", lambda *_: writes.append(2))
    result = cli.run(
        {
            "state_directory": str(tmp_path),
            "database_dsn": "unused",
            "shop_id": "unused",
            "shop_secret": "unused",
            "spreadsheet_id": "unused",
            "google_credentials_file": "unused",
        },
        True,
    )
    assert result["operations"] == 1
    assert result["dry_run"] is True
    assert writes == []


def test_database_reads_are_bounded_readonly(monkeypatch):
    from contextlib import nullcontext

    calls = []

    def execute(sql, params=None):
        calls.append((sql, params))
        return SimpleNamespace(fetchall=lambda: [])

    db = SimpleNamespace(execute=execute, transaction=lambda: nullcontext())
    monkeypatch.setattr(
        "finance_exporter.runtime.psycopg.connect",
        lambda *args, **kwargs: nullcontext(db),
    )
    assert read_orders("unused", 60) == []
    assert calls[0][0].endswith("REPEATABLE READ READ ONLY")
    assert calls[1][0] == "SET LOCAL statement_timeout = '5s'"
    assert calls[2][0] == "SET LOCAL lock_timeout = '1s'"
    assert calls[3][1] == (61,)
    assert "WHERE o.provider='yookassa'" in calls[3][0]


def test_expanding_snapshot_copies_formats_without_appending_payments(order, payload):
    sheets, calls = sheets_client()
    rows = rows_for(order, payload) * 1000
    sheets.publish(rows, 46305)
    batch = [c for c in calls if c[0] == "POST"][-1][2]["json"]["requests"]
    assert batch[0]["appendDimension"]["length"] == 5
    assert batch[1]["copyPaste"]["pasteType"] == "PASTE_FORMAT"
    assert batch[1]["copyPaste"]["destination"]["startRowIndex"] == 1000
    assert all("appendCells" not in item for item in batch)


def test_readback_mismatch_is_not_reported_successful(order, payload):
    sheets, _ = sheets_client()
    original = sheets.http.request

    def request(method, url, **kwargs):
        if "A6:Q" in url:
            return {"values": []}
        return original(method, url, **kwargs)

    sheets.http.request = request
    with pytest.raises(ExportError, match="readback mismatch"):
        sheets.publish(rows_for(order, payload), 46305)


def test_template_bootstrap_is_separate_and_does_not_install_ownership():
    ids = {
        title: n
        for n, title in enumerate(
            ["Пополнения", "Дашборд", "Расходы", "По дням", "По месяцам", "Инструкция"]
        )
    }
    requests = prepare_requests(ids)
    assert all(len(request) == 1 for request in requests)
    assert not any("createDeveloperMetadata" in request for request in requests)
    marker = ownership_request(ids["Пополнения"])
    assert marker["createDeveloperMetadata"]["developerMetadata"]["location"] == {
        "sheetId": ids["Пополнения"]
    }


@pytest.mark.parametrize("delta,accepted", [(1e-10, True), (0.01, False)])
def test_readback_allows_only_subcent_numeric_rounding(order, payload, delta, accepted):
    sheets, _ = sheets_client()
    original = sheets.http.request

    def request(method, url, **kwargs):
        result = original(method, url, **kwargs)
        if "A6:Q" in url:
            result = copy.deepcopy(result)
            result["values"][0][0] += delta
        return result

    sheets.http.request = request
    if accepted:
        sheets.publish(rows_for(order, payload), 46305)
    else:
        with pytest.raises(ExportError, match="readback mismatch"):
            sheets.publish(rows_for(order, payload), 46305)


def test_google_auth_retries_transport_failure_only(monkeypatch):
    monkeypatch.setattr("finance_exporter.runtime.time.sleep", lambda *_: None)
    calls = []

    def transport(*args, **kwargs):
        calls.append(kwargs)
        if len(calls) < 3:
            raise TransportError("secret details")

    credentials = SimpleNamespace(refresh=lambda request: request(url="unused"))
    refresh_google(credentials, transport)
    assert len(calls) == 3
    assert calls[0]["timeout"] == (10, 30)


def test_google_auth_failure_is_bounded_and_sanitized(monkeypatch):
    monkeypatch.setattr("finance_exporter.runtime.time.sleep", lambda *_: None)
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise TransportError("private-key=NEVER-PRINT")

    credentials = SimpleNamespace(refresh=lambda request: request(url="unused"))
    with pytest.raises(ExportError, match="Google authentication network failure"):
        refresh_google(credentials, fail)
    assert len(calls) == 3


def test_google_auth_does_not_retry_invalid_credentials():
    calls = []

    def fail(request):
        calls.append(1)
        raise RefreshError("invalid grant")

    with pytest.raises(RefreshError):
        refresh_google(SimpleNamespace(refresh=fail), lambda **kwargs: None)
    assert calls == [1]
