"""State-change Telegram alerts without repeating an ongoing incident every run."""
# Command arguments are fixed; the HTTPS health URL is root-owned configuration.
# ruff: noqa: S603, S310

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.request import Request, urlopen


RECOVERY_STABLE_SECONDS = 6 * 60


def command(args):
    return subprocess.check_output(args, timeout=30, text=True).strip()


def alerts(config):
    problems = {}
    disk = shutil.disk_usage("/")
    if disk.used / disk.total >= 0.85:
        problems["disk"] = (
            "Диск заполнен на " + str(round(100 * disk.used / disk.total)) + "%"
        )
    directory = Path(config["backup_directory"])
    for database in ("balagan", "balagan_billing"):
        files = list(directory.glob(database + "-*.dump"))
        if not files or time.time() - max(p.stat().st_mtime for p in files) > 30 * 3600:
            problems["backup-" + database] = "Нет свежей резервной копии БД " + database
    if config["role"] == "edge":
        try:
            with urlopen(config["health_url"], timeout=15) as response:
                if response.status != 200:
                    raise ValueError("Unhealthy Core")
        except Exception:
            problems["core-http"] = "Ядро не отвечает на проверку HTTPS"
    else:
        result = command(
            [
                "systemctl",
                "show",
                "balagan-core-backup.service",
                "-p",
                "Result",
                "--value",
            ]
        )
        if result != "success":
            problems["backup-job"] = (
                "Ночное резервное копирование завершилось с ошибкой"
            )
        queries = [
            (
                "balagan",
                "SELECT count(*) FROM nodes WHERE status='active' AND "
                "(pool IS NULL OR pool!='subscription-edge') AND "
                "(last_seen IS NULL OR last_seen<now()-interval '3 minutes')",
                "nodes",
                "VPN-ноды не сообщают о состоянии более 3 минут",
            ),
            (
                "balagan",
                "SELECT count(*) FROM nodes WHERE status='active' AND "
                "pool='subscription-edge' AND "
                "(last_seen IS NULL OR last_seen<now()-interval '3 minutes')",
                "subscription-edge",
                "Сервер подписок не сообщает о состоянии более 3 минут",
            ),
            (
                "balagan_billing",
                "SELECT count(*) FROM provision_jobs WHERE status IN "
                "('pending','provisioning','retry_wait') "
                "AND created_at<now()-interval '5 minutes'",
                "delivery",
                "Выдача подписки ожидает более 5 минут",
            ),
        ]
        for database, sql, key, message in queries:
            try:
                value = int(
                    command(
                        [
                            "docker",
                            "exec",
                            config["postgres"],
                            "psql",
                            "-U",
                            "postgres",
                            "-d",
                            database,
                            "-Atc",
                            sql,
                        ]
                    )
                )
                if value:
                    problems[key] = message + f" ({value})"
            except Exception:
                problems["database"] = "Не удалось проверить состояние PostgreSQL"
    return problems


def notify(config, message):
    failures = []
    for recipient in config["recipients"]:
        try:
            body = json.dumps({"chat_id": recipient, "text": message}).encode()
            request = Request(
                "https://api.telegram.org/bot" + config["token"] + "/sendMessage",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            with urlopen(request, timeout=15) as response:
                if not json.load(response).get("ok"):
                    raise ValueError("Telegram delivery rejected")
        except Exception as error:
            # Exception text can contain the bot token; log only its type.
            failures.append(type(error).__name__)
    if failures:
        raise RuntimeError("Telegram notification failed: " + ",".join(failures))


def check(config, state_path):
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    current = alerts(config)
    now = time.time()
    for key in sorted(set(current) | set(state)):
        previous = state.get(key, {})
        if key in current:
            previous.pop("recovery_started_at", None)
            if not previous or now - previous.get("sent", 0) > 6 * 3600:
                notify(config, "⚠️ BALAGAN / " + config["role"] + "\n" + current[key])
                state[key] = {"sent": now}
            elif key in state:
                state[key] = previous
        else:
            recovery_started_at = previous.get("recovery_started_at")
            if recovery_started_at is None:
                previous["recovery_started_at"] = now
                state[key] = previous
            elif now - recovery_started_at >= RECOVERY_STABLE_SECONDS:
                notify(config, "✅ BALAGAN / " + config["role"] + "\nВосстановлено: " + key)
                state.pop(key, None)
    state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = state_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state))
    temporary.replace(state_path)


if __name__ == "__main__":
    import sys

    config = json.loads(Path("/etc/balagan-ops/monitor.json").read_text())
    if "--test" in sys.argv:
        notify(config, "✅ BALAGAN: проверка оповещений на " + config["role"])
    elif len(sys.argv) == 3 and sys.argv[1] == "--failure-unit":
        unit = sys.argv[2]
        if re.fullmatch(r"balagan-[A-Za-z0-9_.@-]+", unit) is None:
            raise SystemExit("invalid failed unit")
        notify(
            config,
            "⚠️ BALAGAN / "
            + config["role"]
            + "\nОшибка службы: "
            + unit
            + "\nПроверьте журнал службы; секреты в уведомление не включены.",
        )
    else:
        check(config, Path("/var/lib/balagan-ops/monitor-state.json"))
