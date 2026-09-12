# BALAGAN Core control plane

FastAPI Core для MVP: PostgreSQL desired state, transactional command outbox,
node-initiated WebSocket gateway, enrollment, reconciliation и стабильные
subscription URL.

Subscription endpoint добавляет стандартное оформление Happ без Provider ID:
название карточки, срок действия, Telegram-ссылки, читаемые имена серверов и
автоматический split routing банков/VK/госсервисов РФ напрямую.
Параметры задаются через `BALAGAN_CORE_SUBSCRIPTION_*`; формат и ограничения
описаны в `docs/subscription.md`.

Профили выдаются в стабильном порядке: TCP+Reality, XHTTP direct, gRPC, затем
XHTTP CDN. В fragment отображается transport (`Reality`, `XHTTP`, `gRPC`), но
Core не меняет ни одного connection parameter в opaque URI от ноды.

Background worker перехватывает временные ошибки PostgreSQL и gateway, пишет
полный traceback в журнал и продолжает dispatch/reconciliation с ограниченным
exponential backoff до 30 секунд. Краткий перезапуск зависимости не требует
ручного рестарта Core.

## Entitlement lifecycle

Core хранит отдельную строку `users` для каждой купленной подписки. Один
`telegram_id` может встречаться несколько раз, а token и client credentials
каждой строки независимы. Идемпотентность создания определяется order-based
`Idempotency-Key`, а не Telegram ID. Совместимый endpoint поиска по Telegram ID
возвращает самую новую строку и не используется для provisioning новых покупок.

Core хранит абсолютный `users.expires_at`. Создание пользователя принимает
необязательный срок, а `PUT /api/v1/users/{user_id}/entitlement` идемпотентно
устанавливает новый срок и восстанавливает suspended-пользователя с прежними
UUID и subscription URL. Background worker каждые 30 секунд переводит истёкших
активных пользователей в `suspended`; через существующий retention lifecycle
через 30 дней начинается удаление.

После изменения transport-параметров ноды оператор вызывает
`POST /api/v1/users/{user_id}/refresh-configs`. Core ставит идемпотентный
`user.upsert`, сохраняет прежний UUID и заменяет опубликованные URI только после
успешного ответа Node Agent.

Для штатного rollout, затрагивающего все опубликованные профили, используется
`POST /api/v1/maintenance/refresh-active-configs`. Endpoint ставит `user.upsert`
только всем активным пользователям; suspended/deleting/deleted не затрагиваются.
Вызов защищён тем же `X-Admin-Key`, что и остальной operator API, и безопасен
для повтора благодаря идемпотентным локальным adapter-операциям.

Перед запуском версии с несколькими подписками необходимо применить migrations
до `0007`:

```bash
.venv/bin/alembic -c core/control-plane/alembic.ini upgrade head
```

## Безопасность границ

- VPN traffic через Core не проходит.
- PostgreSQL опубликован на хосте только через `127.0.0.1:5432`; внешние
  интерфейсы порт `5432/tcp` не слушают.
- Client configs хранятся как opaque Fernet ciphertext и расшифровываются
  только при выдаче подписки.
- Private node keys никогда не поступают в Core; enrollment подписывает CSR.
- `POST /control/v1/certificate/rotate` принимает CSR только от уже
  аутентифицированной mTLS-ноды и сохраняет её identity при обновлении chain.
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
