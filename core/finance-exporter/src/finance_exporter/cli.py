from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from .data import ExportError, build_rows, serial_date
from .runtime import Cache, Http, Sheets, YooKassa, enrich, read_orders, singleton


def notify(cache: Cache, path: str | None, failed: bool) -> None:
    if not path:
        return
    last = float(cache.state("last_alert") or 0)
    previous = cache.state("incident") == "1"
    if failed and previous and time.time() - last < 21600:
        return
    if not failed and not previous:
        return
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
        text = (
            "BALAGAN: финансовая выгрузка не выполнена. "
            "Таблица может быть устаревшей; проверьте balagan-finance.service. "
            "Оплата и выдача подписок работают независимо."
            if failed
            else "BALAGAN: финансовая выгрузка восстановлена. Таблица обновлена."
        )
        http = Http(budget=6)
        for recipient in config["recipients"]:
            response = http.request(
                "POST",
                f"https://api.telegram.org/bot{config['token']}/sendMessage",
                json={"chat_id": recipient, "text": text},
            )
            if response.get("ok") is not True:
                raise ExportError("Telegram rejected finance alert")
        cache.state("incident", "1" if failed else "0")
        cache.state("last_alert", str(time.time()))
    except Exception:
        print("Finance notification failed; details suppressed", file=sys.stderr)


def run(config: dict, dry_run: bool) -> dict:
    directory = Path(config["state_directory"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with singleton(directory / "export.lock"):
        cache = Cache(directory / "cache.sqlite3")
        try:
            orders = read_orders(config["database_dsn"], config.get("max_rows", 10000))
            http = Http(budget=config.get("max_api_requests", 200))
            provider = YooKassa(config["shop_id"], config["shop_secret"], http)
            payments, refunds = enrich(orders, provider, cache)
            rows = build_rows(orders, payments, refunds)
            if len(rows) > config.get("max_rows", 10000):
                raise ExportError("Operation row budget exceeded")
            sheets = Sheets(
                config["spreadsheet_id"], config["google_credentials_file"], http
            )
            if dry_run:
                sheets.metadata()
            else:
                identifiers = {row[1] for row in rows}
                previous = set(json.loads(cache.state("published_ids") or "[]"))
                if not previous.issubset(identifiers):
                    raise ExportError("Historical operations disappeared from Billing")
                sheets.publish(rows, serial_date(datetime.now(UTC).isoformat()))
                cache.state("published_ids", json.dumps(sorted(identifiers)))
                cache.state("last_success", datetime.now(UTC).isoformat())
                notify(cache, config.get("alert_config_file"), False)
            return {
                "dry_run": dry_run,
                "orders": len(orders),
                "operations": len(rows),
                "successful_payments": sum(
                    r[3] == "Пополнение" and r[4] == "Успешно" for r in rows
                ),
                "refunds": sum(r[3] == "Возврат" for r in rows),
                "unknown_deductions": sum(
                    r[4] == "Успешно" and r[11] == "Неизвестно" for r in rows
                ),
            }
        except Exception:
            if not dry_run:
                notify(cache, config.get("alert_config_file"), True)
            raise
        finally:
            cache.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--notify-failure", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        config = json.loads(args.config.read_text(encoding="utf-8"))
        if args.notify_failure:
            cache = Cache(Path(config["state_directory"]) / "cache.sqlite3")
            try:
                notify(cache, config.get("alert_config_file"), True)
            finally:
                cache.close()
            return 0
        print(json.dumps(run(config, args.dry_run), ensure_ascii=False))
        return 0
    except ExportError as exc:
        print(str(exc), file=sys.stderr)
    except Exception:
        # Provider/Google/DB exceptions can contain tokens, DSNs or user data.
        print("Finance export failed; sensitive details suppressed", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
