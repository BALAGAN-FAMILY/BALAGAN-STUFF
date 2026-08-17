# BALAGAN Core control plane

FastAPI Core для MVP: PostgreSQL desired state, transactional command outbox,
node-initiated WebSocket gateway, enrollment, reconciliation и стабильные
subscription URL.

## Безопасность границ

- VPN traffic через Core не проходит.
- Client configs хранятся как opaque Fernet ciphertext и расшифровываются
  только при выдаче подписки.
- Private node keys никогда не поступают в Core; enrollment подписывает CSR.
- ASGI процесс слушает loopback. mTLS завершается доверенным ingress, который
  удаляет внешний `X-Balagan-Node-Id` и выставляет его только после проверки
  node certificate. Публиковать ASGI порт напрямую запрещено.
- Core не выполняет shell-команды и не запускает Ansible.

## Локальная проверка

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e './core/control-plane[dev]'
.venv/bin/pytest core/control-plane/tests
.venv/bin/alembic -c core/control-plane/alembic.ini upgrade head
```

Fernet key для отдельного окружения создаётся один раз и хранится вне Git:

```bash
python3.12 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

`Base.metadata.create_all()` используется только тестами. Production schema
изменяется исключительно миграциями Alembic.

## Резервное копирование PostgreSQL

Файлы из `ops/` устанавливают ежедневный systemd timer. Скрипт создаёт custom
format dump во временный файл, проверяет его через `pg_restore --list`, атомарно
публикует архив и SHA-256, затем удаляет архивы старше заданного retention.

По умолчанию backup создаётся пользователем `postgres` в
`/var/backups/balagan-postgres` и хранится 14 дней. Наличие локального dump не
заменяет offsite-копию или PITR; restore необходимо регулярно репетировать на
отдельной базе.

`balagan-core-healthcheck.timer` каждые пять минут проверяет systemd services,
loopback health Core, PostgreSQL readiness и наличие dump не старше 36 часов.
Неуспешный oneshot остаётся в состоянии failed и записывает причину в journal;
доставку внешнего алерта следует подключить отдельно.
