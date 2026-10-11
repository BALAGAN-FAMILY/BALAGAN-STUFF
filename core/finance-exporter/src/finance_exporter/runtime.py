from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import psycopg
import requests
from google.auth.exceptions import TransportError
from google.auth.transport.requests import Request
from google.oauth2.service_account import Credentials
from psycopg.rows import dict_row

from .data import HEADERS, ExportError, minimal_payment, minimal_refund

QUERY = """
SELECT o.id, o.provider_payment_id, o.amount_rubles, o.currency, o.plan_code,
       o.operation, o.discount_amount_rubles, c.telegram_id,
       EXISTS(SELECT 1 FROM payment_events e WHERE e.order_id=o.id
              AND e.provider='yookassa' AND e.event_type='payment.succeeded')
              AS has_paid_event,
       ARRAY(SELECT split_part(e.provider_event_id, ':', 1)
             FROM payment_events e WHERE e.order_id=o.id
             AND e.provider='yookassa' AND e.event_type='refund.succeeded'
             ORDER BY e.id) AS refund_ids
FROM orders o JOIN customers c ON c.id=o.customer_id
WHERE o.provider='yookassa' AND o.provider_payment_id IS NOT NULL
ORDER BY o.id LIMIT %s
"""


def read_orders(dsn: str, max_rows: int) -> list[dict]:
    try:
        with psycopg.connect(dsn, connect_timeout=10, row_factory=dict_row) as db:
            with db.transaction():
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                db.execute("SET LOCAL statement_timeout = '5s'")
                db.execute("SET LOCAL lock_timeout = '1s'")
                orders = db.execute(QUERY, (max_rows + 1,)).fetchall()
        if len(orders) > max_rows:
            raise ExportError("Billing row budget exceeded")
        if any(order["currency"] != "RUB" for order in orders):
            raise ExportError("Billing contains non-RUB orders")
        return orders
    except psycopg.Error as exc:
        raise ExportError("Billing read-only query failed") from exc


class Cache:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS cache "
            "(key TEXT PRIMARY KEY, value TEXT, at REAL)"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT)"
        )

    def get(self, key: str, ttl: int) -> dict | None:
        row = self.db.execute(
            "SELECT value, at FROM cache WHERE key=?", (key,)
        ).fetchone()
        if row and time.time() - row[1] < ttl:
            return json.loads(row[0])
        return None

    def put(self, key: str, value: dict):
        self.db.execute(
            "INSERT OR REPLACE INTO cache VALUES (?, ?, ?)",
            (key, json.dumps(value), time.time()),
        )
        self.db.commit()

    def state(self, key: str, value: str | None = None) -> str | None:
        if value is not None:
            self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, value))
            self.db.commit()
        row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def close(self):
        self.db.close()


class Http:
    def __init__(self, session=None, budget: int = 200):
        self.session = session or requests.Session()
        self.budget = budget

    def request(self, method: str, url: str, **kwargs) -> dict:
        for attempt in range(3):
            if self.budget <= 0:
                raise ExportError("HTTP request budget exhausted")
            self.budget -= 1
            try:
                response = self.session.request(
                    method, url, timeout=(10, 30), allow_redirects=False, **kwargs
                )
            except requests.RequestException:
                if attempt == 2:
                    raise ExportError("Remote API network failure") from None
            else:
                if response.status_code < 300 and response.status_code >= 200:
                    try:
                        return response.json()
                    except ValueError:
                        raise ExportError("Remote API returned invalid JSON") from None
                if response.status_code != 429 and response.status_code < 500:
                    raise ExportError(
                        f"Remote API returned HTTP {response.status_code}"
                    )
                if attempt == 2:
                    raise ExportError("Remote API retry limit exceeded")
            time.sleep(2**attempt)
        raise ExportError("Remote API failed")


class YooKassa:
    def __init__(self, shop_id: str, secret: str, http: Http):
        self.auth = (shop_id, secret)
        self.http = http

    def get(self, kind: str, identifier: str) -> dict:
        if kind not in {"payments", "refunds"} or not re.fullmatch(
            r"[a-zA-Z0-9-]{1,128}", identifier
        ):
            raise ExportError("Invalid provider resource ID")
        return self.http.request(
            "GET", f"https://api.yookassa.ru/v3/{kind}/{identifier}", auth=self.auth
        )


def enrich(orders: list[dict], provider: YooKassa, cache: Cache) -> tuple[dict, dict]:
    payments, refunds = {}, {}
    for order in orders:
        identifier = order["provider_payment_id"]
        key = "payment:" + identifier
        # Pending/missing fees retry hourly. Complete historical payments refresh daily.
        payment = cache.get(key, 86400)
        if (
            payment
            and not payment.get("test")
            and (
                payment["status"] in {"pending", "waiting_for_capture"}
                or payment["fee"] is None
            )
        ):
            payment = cache.get(key, 3500)
        # A new Billing event invalidates a cached pending payment immediately.
        if (
            payment
            and not payment.get("test")
            and order["has_paid_event"]
            and payment["status"] != "succeeded"
        ):
            payment = None
        if payment is None:
            payment = minimal_payment(provider.get("payments", identifier), order)
            cache.put(key, payment)
        elif (
            not payment.get("test")
            and Decimal(payment["amount"]) != order["amount_rubles"]
        ):
            raise ExportError("Cached amount disagrees with Billing")
        payments[identifier] = payment
        if payment["test"]:
            continue
        for refund_id in order["refund_ids"]:
            refund = cache.get("refund:" + refund_id, 86400)
            if refund is None:
                refund = minimal_refund(
                    provider.get("refunds", refund_id), refund_id, identifier
                )
                cache.put("refund:" + refund_id, refund)
            if refund["payment_id"] != identifier:
                raise ExportError("Cached refund belongs to a different payment")
            refunds[refund_id] = refund
        # A new refund event can precede expiration of the payment cache.
        if payment["refunded"] is not None:
            total = sum(Decimal(refunds[r]["amount"]) for r in order["refund_ids"])
            if total != Decimal(payment["refunded"]):
                payment = minimal_payment(provider.get("payments", identifier), order)
                cache.put(key, payment)
                payments[identifier] = payment
    return payments, refunds


def cell(value) -> dict:
    if value == "" or value is None:
        return {}
    kind = "numberValue" if isinstance(value, (int, float)) else "stringValue"
    return {"userEnteredValue": {kind: value}}


def refresh_google(credentials, request=None):
    transport = request if request is not None else Request()
    for attempt in range(3):
        try:
            credentials.refresh(
                lambda *args, **kwargs: transport(
                    *args, **{**kwargs, "timeout": (10, 30)}
                )
            )
            return
        except TransportError:
            if attempt == 2:
                raise ExportError("Google authentication network failure") from None
            time.sleep(2**attempt)


class Sheets:
    def __init__(self, spreadsheet_id: str, credentials_file: str, http: Http):
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", spreadsheet_id):
            raise ExportError("Invalid spreadsheet ID")
        credentials = Credentials.from_service_account_file(
            credentials_file, scopes=["https://www.googleapis.com/auth/spreadsheets"]
        )
        refresh_google(credentials)
        self.headers = {"Authorization": "Bearer " + credentials.token}
        self.base = "https://sheets.googleapis.com/v4/spreadsheets/" + spreadsheet_id
        self.http = http

    def metadata(self) -> dict:
        return self.http.request(
            "GET",
            self.base,
            headers=self.headers,
            params={
                "fields": "spreadsheetId,properties(timeZone),"
                "developerMetadata,sheets(properties,developerMetadata)"
            },
        )

    def publish(self, rows: list[list], now_serial: float) -> None:
        meta = self.metadata()
        if meta["properties"]["timeZone"] != "Europe/Moscow":
            raise ExportError("Spreadsheet timezone must be Europe/Moscow")
        sheets = {s["properties"]["title"]: s["properties"] for s in meta["sheets"]}
        if "Пополнения" not in sheets or "Дашборд" not in sheets:
            raise ExportError("Expected template sheets are missing")
        raw = sheets["Пополнения"]
        sheet_id = raw["sheetId"]
        markers = list(meta.get("developerMetadata", []))
        for sheet in meta["sheets"]:
            markers.extend(sheet.get("developerMetadata", []))
        managed = any(
            m.get("metadataKey") == "balagan_finance_schema"
            and m.get("metadataValue") == "1"
            and m.get("location", {}).get("sheetId") == sheet_id
            for m in markers
        )
        if not managed:
            raise ExportError("Template is not initialized; refusing to overwrite")
        header = self.http.request(
            "GET", self.base + "/values/'Пополнения'!A5:Q5", headers=self.headers
        )
        if header.get("values") != [HEADERS]:
            raise ExportError("Managed headers changed; refusing to overwrite")
        requests_body = []
        needed = max(6, 5 + len(rows))
        old_count = raw["gridProperties"]["rowCount"]
        if needed > old_count:
            requests_body.append(
                {
                    "appendDimension": {
                        "sheetId": sheet_id,
                        "dimension": "ROWS",
                        "length": needed - old_count,
                    }
                }
            )
            requests_body.append(
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": sheet_id,
                            "startRowIndex": 5,
                            "endRowIndex": 6,
                            "startColumnIndex": 0,
                            "endColumnIndex": 17,
                        },
                        "destination": {
                            "sheetId": sheet_id,
                            "startRowIndex": old_count,
                            "endRowIndex": needed,
                            "startColumnIndex": 0,
                            "endColumnIndex": 17,
                        },
                        "pasteType": "PASTE_FORMAT",
                    }
                }
            )
        if rows:
            requests_body.append(
                {
                    "updateCells": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 5,
                            "endRowIndex": 5 + len(rows),
                            "startColumnIndex": 0,
                            "endColumnIndex": 17,
                        },
                        "rows": [{"values": [cell(v) for v in row]} for row in rows],
                        "fields": "userEnteredValue",
                    }
                }
            )
        # Values-only clear of the old tail, in the SAME atomic batch as the snapshot.
        if 5 + len(rows) < old_count:
            requests_body.append(
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 5 + len(rows),
                            "endRowIndex": old_count,
                            "startColumnIndex": 0,
                            "endColumnIndex": 17,
                        },
                        "cell": {},
                        "fields": "userEnteredValue",
                    }
                }
            )
        requests_body.append(
            {
                "updateCells": {
                    "start": {
                        "sheetId": sheets["Дашборд"]["sheetId"],
                        "rowIndex": 18,
                        "columnIndex": 1,
                    },
                    "rows": [{"values": [cell(now_serial)]}],
                    "fields": "userEnteredValue",
                }
            }
        )
        body = {"requests": requests_body}
        if len(json.dumps(body).encode()) > 1_900_000:
            raise ExportError("Atomic Sheets payload budget exceeded")
        self.http.request(
            "POST", self.base + ":batchUpdate", headers=self.headers, json=body
        )
        verified = self.http.request(
            "GET",
            self.base + f"/values/'Пополнения'!A6:Q{max(6, 5 + len(rows))}",
            headers=self.headers,
            params={"valueRenderOption": "UNFORMATTED_VALUE"},
        ).get("values", [])
        padded = [row + [""] * (17 - len(row)) for row in verified]
        matches = len(padded) == len(rows) and all(
            len(actual) == len(expected)
            and all(
                math.isclose(a, b, rel_tol=0, abs_tol=1e-9)
                if isinstance(a, (int, float)) and isinstance(b, (int, float))
                else a == b
                for a, b in zip(actual, expected, strict=True)
            )
            for actual, expected in zip(padded, rows, strict=True)
        )
        if not matches:
            raise ExportError("Sheets readback mismatch; report needs inspection")


@contextmanager
def singleton(path: Path):
    # Kernel lock releases on crash; no stale PID file or overlapping timer/manual run.
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.write(b"0")
                handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ExportError("Another finance export is running") from None
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
