# BALAGAN Core control plane

Core хранит желаемое состояние доступа в PostgreSQL, ставит команды в outbox
вместе с изменениями подписки и доставляет их через исходящий WSS ноды.
[Маршруты](../../docs/backend.md) · [Агенты](../../docs/provisioner.md) · [Выдача](../../docs/subscription.md)

Family API также хранит управляемые операции замены ноды (ADR 0032):
`/api/v1/family/node-rotations`. `prepare` не создаёт платных ресурсов;
`start` требует отдельного `confirmed=true`, перенос — подтверждения теста.
Доступ требует `X-Family-Key`, `X-Family-Admin-Id` и явной настройки
`BALAGAN_CORE_NODE_ROTATION_ADMIN_IDS` (JSON список Telegram ID, по умолчанию
пустой). Допустимые logical targets задаёт
`BALAGAN_CORE_NODE_ROTATION_SOURCE_NAMES` (список исходных нод задаётся в закрытой конфигурации).
Миграция `0018` создаёт durable операции и notification outbox; preview URL
шифруется тем же ConfigCipher, что client configs. Worker выполняет внешние
действия отдельно от HTTP API и сохраняет logical Node ID при переносе.
Контракт этапов, восстановления, fencing и helpers:
[`NODE_ROTATION_CONTRACT.md`](NODE_ROTATION_CONTRACT.md).

Subscription endpoint добавляет стандартное оформление Happ без Provider ID:
название карточки, срок действия, Telegram-ссылки, читаемые имена серверов и
автоматический split routing банков/VK/госсервисов РФ напрямую.
Параметры задаются через `BALAGAN_CORE_SUBSCRIPTION_*`; формат и ограничения
описаны в `docs/subscription.md`.

Профили выдаются в стабильном порядке: TCP+Reality, XHTTP direct, gRPC, затем
XHTTP CDN. В fragment отображается transport (`Reality`, `XHTTP`, `gRPC`), но
Core не меняет ни одного connection parameter в opaque URI от ноды.

Отображение каждого inbound управляется непосредственно через
`inbound_instances`: `name` задаёт точный fragment URI в клиентском приложении,
а `status=FALSE` скрывает профиль из всех subscription URL. Возврат
`status=TRUE` публикует уже подготовленный конфиг снова, без ротации UUID и
без повторного provisioning. Техническая доступность агента хранится отдельно
в `runtime_status` и обновляется capability report ноды.

Background worker перехватывает временные ошибки PostgreSQL и gateway, пишет
полный traceback в журнал и продолжает dispatch/reconciliation с ограниченным
exponential backoff до 30 секунд. Краткий перезапуск зависимости не требует
ручного рестарта Core.

## Жизненный цикл доступа

Core хранит одну строку `users` на Telegram account и несколько строк
`subscriptions` на пользователя. У каждой подписки независимы token, status,
generation, access tier, expiry, assignments, configs и traffic counters.
Идемпотентность создания определяется order-based `Idempotency-Key`.

Числовой `subscriptions.id` одновременно остаётся identity, передаваемой Node
Agent в поле протокола `user_id`. Миграция сохраняет прежние значения ID, поэтому
существующие UUID и client credentials на нодах не ротируются. Новые API routes
используют `/api/v1/subscriptions/{subscription_id}`; старые `/users/{id}`
оставлены как совместимые aliases.

После изменения transport-параметров ноды оператор вызывает
`POST /api/v1/users/{user_id}/refresh-configs`. Core ставит идемпотентный
`user.upsert`, сохраняет прежний UUID и заменяет опубликованные URI только после
успешного ответа Node Agent.

Для штатного rollout, затрагивающего все опубликованные профили, используется
`POST /api/v1/maintenance/refresh-active-configs`. Endpoint ставит `user.upsert`
только всем активным пользователям; suspended/deleting/deleted не затрагиваются.
Вызов защищён тем же `X-Admin-Key`, что и остальной operator API, и безопасен
для повтора благодаря идемпотентным локальным adapter-операциям.

Для админ-панели используется фоновый `POST /api/v1/maintenance/refresh-jobs`
с `scope=admins|all`, `actor_telegram_id` и списком текущих администраторов
Billing. `admins` выбирает только активные личные (`kind=regular`) подписки
этих Telegram ID; `all` выбирает все активные, включая family. Запрос
возвращает `202` и `job_id`; `GET /api/v1/maintenance/refresh-jobs/{job_id}`
показывает ход обновления, состояние команд и подтверждения реплики. Одновременно работает не более
одного задания (`409` для второго). Worker обрабатывает по одной подписке за
транзакцию и продолжает после рестарта. После постановки он ждёт успешного
результата всех команд `user.upsert` от нод, затем сверяет обновлённое тело
каждой подписки с манифестом настроенной edge-реплики. Только после этого
возвращает `complete`; ошибка или истечение команды возвращает `failed`.

Перед обновлением Core для админского refresh необходимо применить миграции
как минимум до `0016` для функции refresh. Для полного выпуска нужен head выбранной версии. Используйте отдельную роль мигратора по [инструкции](../../docs/database-role-isolation.md). Команда в подготовленном окружении:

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
