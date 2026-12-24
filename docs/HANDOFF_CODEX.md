# HANDOFF CODEX — BALAGAN Platform

> Исторический документ. Для работы с актуальной версией сверяйтесь с [состоянием системы](current-state.md), [архитектурой](architecture.md) и [диагностикой](operations.md).

> Этот документ — полный handoff для AI-разработчика (Codex, Claude и др.).
> Прочитай его полностью перед любыми действиями с кодом.
> Последнее обновление: 4 июля 2026.

## Актуализация от 4 июля 2026

Production Core развернут и работает: Backend, PostgreSQL, Telegram Bot,
Provisioner и Subscription Hub. NL1 зарегистрирована как `eu-nl-1`, Provisioner
создает клиентов в 3x-ui, Backend регистрирует `vpn_clients`, Sub Hub выдает
VLESS Reality subscription. В Sub Hub исправлена генерация VLESS URI:
добавлен обязательный параметр `encryption=none`.

Текущая нерешенная проблема не в CRUD/Subscription path, а в VLESS/REALITY
handshake на стороне реального клиента. Во время подключения Xray фиксирует:

```text
REALITY: processed invalid connection from <client-ip>:<port>: failed to read client hello
```

Проверено и исключено:

- UUID, publicKey/privateKey, shortId, flow, SNI и inbound совпадают.
- Клиент существует в 3x-ui и в runtime Xray.
- TCP до NL1 доходит; tcpdump видит handshake.
- UFW/NAT/reverse proxy не объясняют проблему.
- Native share link 3x-ui для NL1 не решил проблему.
- Старая рабочая DE-нода `45.9.116.138` подключена к новой архитектуре как
  `eu-de-old`; Provisioner штатно создал клиента и Sub Hub выдал URI, но у
  пользователя симптом остался тем же.

Следующая сессия должна начинаться с анализа VLESS/REALITY handshake. Не
менять транспорт на gRPC/WS и не менять архитектуру без доказательств.
Ближайший контроль: создать клиента на старой DE-ноде именно через web UI
3x-ui, экспортировать native share link и сравнить с Provisioner-created
client только если manual UI client заработает.

## Актуализация от 3 июля 2026

Единственная рабочая копия для разработки: `BALAGAN-STUFF`. Локальный стек
запускается из этой директории командой:

```bash
docker compose --env-file .env -p balagan-stuff up -d --build
```

Старый локальный compose-проект `balagan-platform` остановлен. Backend,
PostgreSQL, Telegram Bot, Subscription Hub и Provisioner реализованы и
поднимаются через `docker-compose.yml`. Bot работает только через Backend API,
Sub Hub — через Backend Internal API, Provisioner — через Backend Internal API
и 3x-ui API.

Исправлено: token endpoint теперь создаёт токен в транзакции без
предварительного API-layer user lookup, поэтому Sub Hub видит выданный токен
через `/internal/v1/subscription-bundle/{token}`. До регистрации первой VPN-ноды
валидная subscription-ссылка ожидаемо возвращает `403`, потому что bundle пока
не содержит VLESS-клиентов.

Следующий этап: подключить первую VPN-ноду, зарегистрировать её в `vpn_nodes`,
проверить работу Provisioner и получение VLESS bundle через Sub Hub.

---

## 1. Текущее состояние проекта

### Что завершено и работает

| Компонент | Состояние | Коммит |
|---|---|---|
| Документация (docs/*.md, ADR 0001–0005) | ✅ Завершено | `5d033e9` |
| Структура репозитория | ✅ Завершено | `047425b` |
| pyproject.toml + venv | ✅ Завершено | `047425b` |
| Settings (pydantic-settings) | ✅ Завершено | `17a8723` |
| Logging (stdlib) | ✅ Завершено | `17a8723` |
| SQLAlchemy модели (10 таблиц) | ✅ Завершено | `24d4f6c` |
| Domain (enums.py, exceptions.py) | ✅ Завершено | `24d4f6c` |
| SQLAlchemy session (asyncpg) | ✅ Завершено | `cfaaa6e` |
| FastAPI main.py + lifespan | ✅ Завершено | `358f88c` |
| Scheduler stub (expiry cron) | ✅ Завершено | `358f88c` |
| Alembic конфиг + env.py | ✅ Завершено | `984226a` |
| Миграция 0001_initial (10 таблиц) | ✅ Завершено | `984226a` |
| Repository Layer (11 репозиториев) | ✅ Завершено | `cbbcdcb` |
| Integration tests (27 тестов) | ✅ Завершено | `cbbcdcb` |
| Service Layer + Robokassa adapter | ✅ Завершено | текущий этап |
| Integration tests Service Layer | ✅ Завершено | текущий этап |
| API v1 + health + Robokassa webhook | ✅ Завершено | текущий этап |
| Integration tests API Layer | ✅ Завершено | текущий этап |

### Что протестировано

- Все 47 интеграционных тестов проходят на PostgreSQL 16 (Docker).
- Миграция: `upgrade head → downgrade base → upgrade head` — без ошибок.
- SAVEPOINT-изоляция между тестами работает корректно.
- Seed-данные (3 тарифных плана) вставляются в migration.

### Что production-ready

На данный момент production-ready:
- Структура проекта и документация
- Схема БД (migration 0001 применима на Core Server)
- Repository Layer (весь, с тестами)
- Service Layer (весь, с тестами)
- API v1 + Robokassa webhook (с тестами)
- Settings + logging

### Что НЕ реализовано (в порядке очерёдности)

1. Internal API (provisioner jobs, vpn-clients, subscription-bundle)
2. Dockerfile для Backend
3. docker-compose.yml
4. Provisioner (отдельный сервис)
5. Subscription Hub (отдельный сервис)
6. Telegram Bot (отдельный сервис)
7. Nginx + TLS конфигурация
8. Применение миграции на production Core Server

---

## 2. Архитектура проекта

### Общая схема

```
TELEGRAM BOT                    VPN-НОДЫ
(aiogram 3.x)                   ─────────────────
     │                          Нода 1 (3x-ui + Xray)
     │ HTTP POST /api/v1/       Нода 2 (3x-ui + Xray)
     ▼                          Нода N (3x-ui + Xray)
BACKEND (FastAPI :8000)              ▲
     │                               │ HTTP (3x-ui API)
     │ SQL (asyncpg)                 │
     ▼                          PROVISIONER
POSTGRESQL (:5432)             (asyncio worker)
     ▲                               │
     │ SQL                           │ HTTP /internal/v1/
     └───────────────────────────────┘

SUBSCRIPTION HUB (:2097)
GET /sub/{token} → VLESS URI bundle (base64)
     │ HTTP GET /internal/v1/subscription-bundle/{token}
     ▼
BACKEND
```

### Core Server

Один VPS (Ubuntu 24.04). Все компоненты работают на нём через Docker Compose:
- Backend (FastAPI)
- PostgreSQL 16
- Provisioner (background worker)
- Telegram Bot
- Subscription Hub

VPN-трафик через Core Server **не проходит**.

### Backend

**FastAPI** на порту 8000 (только localhost, доступ через Nginx).

Ключевые принципы:
- **Единственный Source of Truth** — только Backend пишет в PostgreSQL.
- Backend **никогда не вызывает 3x-ui** — только Provisioner.
- Все деньги в **копейках** (INTEGER).
- `payments.inv_id` — BIGINT GENERATED ALWAYS AS IDENTITY (для Robokassa InvId).

Точка входа: `backend/app/main.py` → `create_app()`.

### PostgreSQL

10 таблиц, 5 ENUM-типов, 39 индексов.
Подключение: `127.0.0.1:5432`, база `balagan`, пользователь `balagan`.

Таблицы:
- `users` — пользователи (telegram_id UQ)
- `plans` — тарифные планы (seed: m1/m3/m12)
- `subscriptions` — подписки (partial unique: один active на user)
- `payments` — платежи (inv_id IDENTITY для Robokassa)
- `payment_events` — события платёжного провайдера (идемпотентность)
- `vpn_nodes` — VPN-ноды с Reality-параметрами
- `vpn_clients` — записи клиентов на нодах (xray_uuid, xray_email)
- `subscription_tokens` — токены для Sub Hub (partial unique WHERE is_active=TRUE)
- `provisioning_jobs` — очередь задач для Provisioner
- `audit_log` — журнал событий

### Repository Layer (реализован)

Слой доступа к данным. 11 репозиториев.

```
`BaseRepository[T]` с аргументами `session` и `model_class`
├── get(id) → T | None
├── save(entity) → T      # flush + refresh
└── delete(entity) → None # delete + flush

Специализированные:
UserRepository              get_by_telegram_id, upsert
PlanRepository              list_active, get_by_code
SubscriptionRepository      get_active_for_user, list_expired_due
PaymentRepository           get_by_inv_id, get_by_idempotency_key, get_pending_for_user_plan
PaymentEventRepository      exists_by_provider_event, create
VpnNodeRepository           list_active
VpnClientRepository         get_for_user_node, list_for_user, list_active_for_node (JOIN sub)
SubscriptionTokenRepository get_active_for_user, get_by_token_value
ProvisioningRepository      list_pending, list_stale, count_pending_for_user_node
AuditLogRepository          create
```

**Правило**: репозитории содержат только SQL-запросы. Никакой логики.

### Service Layer (реализован)

Бизнес-логика. Каждый service получает AsyncSession, создаёт нужные репозитории, оркестрирует операции.

Реализованные services:
- `UserService` — upsert, get_by_telegram_id, ban
- `PlanService` — list_active, get_by_code
- `SubscriptionService` — activate_or_extend, expire_batch, get_active
- `PaymentService` — initiate, process_webhook (Robokassa)
- `TokenService` — get_or_create, revoke, get_bundle_data
- `ProvisioningService` — schedule_all_nodes, reset_stale
- `ProvisionerService` — alias для терминологии Internal API / Provisioner

Services управляют транзакциями (`async with session.begin()`).

### Provisioner (НЕ реализован)

Отдельный asyncio-процесс. Не является HTTP-сервером.

Компоненты:
- `worker.py` — poll `/internal/v1/jobs/pending` каждые 5 сек, выполнить, доложить.
- `reconciler.py` — каждые 30 мин сравнивает ожидаемое (PostgreSQL) с фактическим (3x-ui).
- `xray_client/` — HTTP к 3x-ui (auth через CSRF, CRUD клиентов).
- `backend_client.py` — HTTP к Backend Internal API.

Запуск: `recover_stale_jobs()` → `run_reconciler_once()` → parallel(worker, reconciler_loop).

### Subscription Hub (НЕ реализован)

Stateless FastAPI на порту 2097.
`GET /sub/{token}` → спросить Backend → собрать VLESS URI → base64 → ответить.

### Telegram Bot (НЕ реализован)

aiogram 3.x. Handlers: /start, /status, /buy, /help. Admin: /grant, /ban, /info.

### VPN-Ноды

Независимые VPS с 3x-ui + Xray. Не знают друг о друге. Данные нод хранятся в `vpn_nodes`.

**Критически важно для 3x-ui:**
- Клиент идентифицируется по `email`: `{user_id}@balagan.vpn` (стабильный).
- UUID (xray_uuid) **ротируется при каждом update** в 3x-ui. Всегда читать новый UUID из ответа и обновлять `vpn_clients.xray_uuid`.
- Аутентификация: GET `/` → CSRF → POST `/login`. Сессия 6 часов. Auto-reauth при 401/403.

---

## 3. Структура репозитория

```
BALAGAN-STUFF/                      ← git root
├── backend/                        ← FastAPI Backend (основная разработка сейчас)
│   ├── app/
│   │   ├── main.py                 ← FastAPI create_app(), lifespan
│   │   ├── config.py               ← Settings (pydantic-settings, читает .env)
│   │   ├── logging_config.py       ← setup_logging()
│   │   ├── scheduler.py            ← expiry cron asyncio.Task (stub, реализовать в services)
│   │   ├── api/
│   │   │   ├── deps.py             ← SessionDep, SettingsDep
│   │   │   ├── v1/router.py        ← /api/v1 роутер (endpoints добавлять здесь)
│   │   │   ├── internal/router.py  ← /internal/v1 роутер
│   │   │   └── webhooks/           ← /webhooks/robokassa (не реализовано)
│   │   ├── services/               ← ПУСТО — следующий этап
│   │   ├── db/
│   │   │   ├── models.py           ← 10 SQLAlchemy Mapped-моделей
│   │   │   ├── session.py          ← async_engine, AsyncSessionLocal, get_session
│   │   │   └── repositories/       ← 11 репозиториев (реализованы)
│   │   ├── adapters/               ← ПУСТО — Robokassa adapter (не реализован)
│   │   └── domain/
│   │       ├── enums.py            ← Python-enum копии 5 PostgreSQL ENUM-типов
│   │       └── exceptions.py       ← доменные исключения (UserBannedError, etc.)
│   ├── migrations/
│   │   ├── env.py                  ← async Alembic env, читает DATABASE_URL из Settings
│   │   ├── script.py.mako          ← шаблон для новых миграций
│   │   └── versions/
│   │       └── 0001_initial.py     ← полная схема + seed данные (планы)
│   ├── tests/
│   │   ├── conftest.py             ← session-scope: alembic upgrade/downgrade
│   │   ├── integration/
│   │   │   ├── conftest.py         ← db_session fixture (SAVEPOINT rollback)
│   │   │   ├── test_user_repo.py
│   │   │   ├── test_plan_repo.py
│   │   │   ├── test_subscription_repo.py
│   │   │   ├── test_payment_repo.py
│   │   │   └── test_provisioning_repo.py
│   │   └── unit/                   ← пусто (добавлять unit-тесты services сюда)
│   ├── pyproject.toml              ← зависимости, pytest config
│   ├── alembic.ini                 ← DATABASE_URL берётся из Settings, не из ini
│   └── .env.example                ← шаблон .env
│
├── provisioner/                    ← НЕ реализован (asyncio worker)
├── telegram_bot/                   ← НЕ реализован (aiogram 3.x)
├── sub_hub/                        ← НЕ реализован (stateless FastAPI)
├── infra/
│   ├── nginx/                      ← НЕ реализован (конфиг Nginx)
│   └── postgres/                   ← init.sql (empty, seed data в миграции)
├── docs/
│   ├── adr/                        ← 5 ADR (0001–0005)
│   ├── archive/                    ← старые данные (IPs нод, пароли БД)
│   ├── architecture.md             ← общая схема системы
│   ├── backend.md                  ← Backend API, структура, правила
│   ├── database.md                 ← PostgreSQL: схема, индексы, ER-диаграмма
│   ├── provisioner.md              ← Provisioner: worker, reconciler
│   ├── subscription.md             ← Subscription Hub
│   ├── vpn.md                      ← VPN-ноды и 3x-ui
│   ├── payments.md                 ← Robokassa интеграция
│   ├── deployment.md               ← развёртывание
│   ├── roadmap.md                  ← этапы реализации
│   └── HANDOFF_CODEX.md            ← этот файл
├── scripts/                        ← bash-скрипты (пусто)
├── AGENTS.md                       ← руководство для AI-ассистентов
└── README.md
```

---

## 4. Архитектурные принципы

### Source of Truth (ADR 0002)

**PostgreSQL — единственный источник истины.** Только Backend пишет в PostgreSQL.  
Provisioner читает задачи через Backend Internal API и сообщает результаты обратно через него же.  
Прямого подключения Provisioner к PostgreSQL нет.

### Независимость VPN-нод (ADR 0004)

VPN-ноды — чёрные ящики. Они не знают друг о друге и не знают о существовании других нод. Каждая нода — независимый VPS с 3x-ui. Provisioner управляет всеми нодами независимо. Ошибка на одной ноде не прерывает работу с другими.

### Почему такая архитектура

- **Один Core Server** вместо микросервисов: проект небольшой, сложность должна быть минимальной.
- **Provisioner как отдельный процесс** (не часть Backend): 3x-ui API нестабилен, ошибки изолированы.
- **Push model** (Provisioner → Ноды): проще, чем Pull. Ноды не должны знать о Backend.
- **Reconciliation каждые 30 мин**: гарантирует eventual consistency без real-time синхронизации.

### Ключевые ADR

| ADR | Решение |
|---|---|
| 0001 | Один Core Server (не облако, не Kubernetes) |
| 0002 | Backend + PostgreSQL = единственный Source of Truth |
| 0003 | Provisioner — отдельный процесс, только он общается с 3x-ui |
| 0004 | VPN-ноды полностью независимы, без бизнес-логики |
| 0005 | Монорепо с flat top-level directories (нет shared packages) |

---

## 5. Что реализовано технически

### FastAPI (backend/app/main.py)

```python
create_app() → FastAPI
lifespan:
  setup_logging()
  scheduler.start()   # asyncio.Task: expiry cron
  yield
  _scheduler_task.cancel()
  await engine.dispose()

Зарегистрированные роутеры:
  /api/v1        (пусто, endpoints добавить)
  /internal/v1   (пусто, endpoints добавить)
  /health        GET → {"status": "ok"}
  /healthz       GET → {"status": "ok"}  # legacy/internal alias
```

### SQLAlchemy (backend/app/db/)

- `session.py`: `create_async_engine(DATABASE_URL, pool_pre_ping=True, pool_size=5)`, `async_sessionmaker(expire_on_commit=False)`
- `models.py`: 10 `DeclarativeBase` моделей, `Mapped[]` + `mapped_column()`
- **Критично**: все `SAEnum` имеют `values_callable=lambda x: [e.value for e in x]` — без этого PostgreSQL получает `.name` (uppercase) вместо `.value` (lowercase).

### Alembic (backend/migrations/)

- `env.py`: async migration через `async_engine_from_config` + `run_sync`. DATABASE_URL берётся из `Settings`, а не из `alembic.ini`.
- `0001_initial.py`: написан через `op.execute(sa.text(...))` на каждую DDL-команду (asyncpg не поддерживает multi-statement в одном execute).

Запуск миграции:
```bash
cd backend
DATABASE_URL="postgresql+asyncpg://balagan:PASSWORD@127.0.0.1:5432/balagan" \
  .venv/bin/alembic upgrade head
```

### Repository Layer

Ключевые особенности реализации:

1. `BaseRepository.save()` вызывает `flush()` + `refresh()` (не commit).
2. `UserRepository.upsert()` использует `insert().on_conflict_do_update()` + `populate_existing=True` в последующем SELECT.
3. `VpnClientRepository.list_active_for_node()` делает JOIN с `subscriptions WHERE status='active'`.
4. `ProvisioningRepository.list_pending()` фильтрует по `scheduled_at <= now()`.
5. `ProvisioningRepository.list_stale()` ищет `in_progress` задачи старше 10 минут.

### Тесты (backend/tests/)

- Изоляция: SAVEPOINT rollback (`join_transaction_mode="create_savepoint"`).
- Setup: `alembic upgrade head` через subprocess перед сессией.
- Teardown: `alembic downgrade base` через subprocess после сессии.
- Запуск: `TEST_DATABASE_URL=... .venv/bin/pytest tests/integration/ -v`

### Исправленные проблемы (не допускать повторения)

| Проблема | Причина | Решение |
|---|---|---|
| `"ROBOKASSA"` вместо `"robokassa"` в PostgreSQL | SQLAlchemy использует `.name` для native enum | `values_callable=lambda x: [e.value for e in x]` |
| upsert возвращает старые данные | identity map кэш | `populate_existing=True` в SELECT после UPSERT |
| asyncpg: multi-statement execute | asyncpg не поддерживает batch DDL | по одному `op.execute()` на каждую команду |
| ENUM создаётся дважды | SQLAlchemy metadata DDL events | migration через raw SQL, не `op.create_table()` |
| `metadata` — зарезервированное имя ORM | DeclarativeBase использует `metadata` | `mapped_column("metadata", JSONB)` с псевдонимом |

---

## 6. Roadmap

### Завершённые этапы

- [x] **Этап 0**: Core Server, документация, ADR, структура репозитория
- [x] **Этап 1 (часть)**: Settings, logging, SQLAlchemy модели, Alembic, Repository Layer, Service Layer, API Layer

### Оставшиеся этапы (в порядке выполнения)

```
Этап 1 (продолжение — Backend):
  [x] Service Layer (services + Robokassa adapter)
  [x] API v1 endpoints
  [ ] Internal API (5 endpoints)
  [x] Robokassa webhook
  [x] Scheduler: подключить SubscriptionService.expire_batch()
  [ ] Dockerfile + docker-compose.yml
  [ ] Применить миграцию на Core Server

Этап 2 (Provisioner):
  [ ] xray_client/ (auth, CRUD, UUID-ротация)
  [ ] worker.py (poll jobs, execute, report)
  [ ] reconciler.py (30-мин сверка)
  [ ] backend_client.py
  [ ] Retry с backoff
  [ ] Dockerfile + добавить в docker-compose.yml

Этап 3 (Telegram Bot):
  [ ] /start, /status, /buy, /help handlers
  [ ] Admin handlers
  [ ] Dockerfile + добавить в docker-compose.yml

Этап 4 (Subscription Hub):
  [ ] GET /sub/{token} → VLESS URI
  [ ] Dockerfile + добавить в docker-compose.yml

Этап 5 (Nginx + TLS):
  [ ] Nginx reverse proxy конфиг
  [ ] Let's Encrypt / TLS

Этап 6 (Production):
  [ ] Зарегистрировать ноды в vpn_nodes
  [ ] backup.sh, health_check.sh
  [ ] Мониторинг, логирование в файлы
```

---

## 7. Следующий этап: Internal API

API Layer реализован поверх `backend/app/services/`:

- `GET /health`
- `POST /api/v1/users`
- `GET /api/v1/users/{telegram_id}`
- `GET /api/v1/plans`
- `GET /api/v1/users/{telegram_id}/subscription`
- `GET /api/v1/users/{telegram_id}/token`
- `POST /api/v1/users/{telegram_id}/token/reissue`
- `POST /api/v1/payments/initiate`
- `POST /webhooks/robokassa`

Также реализованы Pydantic DTO, dependency injection для services,
централизованные exception handlers и OpenAPI.

Покрытие: полный backend test suite — 47 integration tests.

### После API Layer — Internal API

Реализовать internal HTTP-слой поверх существующих services:

- Internal API: provisioner jobs, vpn-clients, subscription-bundle

Ниже сохранён контракт Service Layer для следующих этапов.

### UserService (backend/app/services/user_service.py)

```python
class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self._user_repo = UserRepository(session)
        self._token_repo = SubscriptionTokenRepository(session)

    async def upsert(self, telegram_id, username, full_name) -> User:
        return await self._user_repo.upsert(telegram_id, username, full_name)

    async def get_by_telegram_id(self, telegram_id) -> User | None:
        return await self._user_repo.get_by_telegram_id(telegram_id)

    async def get_by_telegram_id_or_raise(self, telegram_id) -> User:
        user = await self._user_repo.get_by_telegram_id(telegram_id)
        if not user:
            raise UserNotFoundError(...)
        return user

    async def ban(self, user_id: UUID) -> User: ...
    async def unban(self, user_id: UUID) -> User: ...
```

### PlanService (backend/app/services/plan_service.py)

```python
class PlanService:
    async def list_active(self) -> list[Plan]: ...
    async def get_by_code(self, code: str) -> Plan: ...  # raises PlanNotFoundError
```

### SubscriptionService (backend/app/services/subscription_service.py)

```python
class SubscriptionService:
    async def activate_or_extend(self, user_id, plan) -> Subscription:
        # Если есть active: UPDATE expires_at += plan.duration_days
        # Если нет: INSERT status=active
        ...

    async def get_active(self, user_id) -> Subscription | None: ...

    async def expire_batch(self) -> int:
        # Для всех с status=active И expires_at < now():
        #   UPDATE status=expired
        #   ProvisioningService.schedule_all_nodes(user_id, operation=disable)
        #   AuditLog.create(...)
        # Вызывается из scheduler.py каждые 5 минут
        ...
```

### TokenService (backend/app/services/token_service.py)

```python
class TokenService:
    async def get_or_create(self, user_id) -> SubscriptionToken:
        token = await self._token_repo.get_active_for_user(user_id)
        if token:
            return token
        return await self._token_repo.save(
            SubscriptionToken(user_id=user_id, token=str(uuid4()))
        )

    async def revoke_and_reissue(self, user_id) -> SubscriptionToken:
        old = await self._token_repo.get_active_for_user(user_id)
        if old:
            old.is_active = False
            old.revoked_at = datetime.now(tz=timezone.utc)
            await self._token_repo.save(old)
        return await self.get_or_create(user_id)

    async def get_bundle_data(self, token: str) -> dict:
        # Для Internal API Sub Hub:
        # 1. Найти token (active)
        # 2. Найти active subscription для user
        # 3. Найти все vpn_clients + vpn_nodes для этого user
        # 4. Вернуть bundle (node params + xray_uuid)
        ...
```

### PaymentService (backend/app/services/payment_service.py)

```python
class PaymentService:
    async def initiate(self, telegram_id, plan_code) -> dict:
        # 1. user_service.get_or_raise(telegram_id)
        # 2. Проверить is_banned → UserBannedError
        # 3. plan_service.get_by_code(plan_code)
        # 4. Проверить pending payment → вернуть existing (идемпотентность)
        # 5. idempotency_key = str(uuid4())
        # 6. INSERT payment {status=pending, inv_id=IDENTITY}
        # 7. robokassa.build_invoice_url(inv_id, amount)
        # 8. return {payment_url, payment_id, inv_id}
        ...

    async def process_robokassa_webhook(self, out_sum, inv_id, signature) -> str:
        # 1. robokassa.verify_webhook_signature(out_sum, inv_id, signature)
        #    → InvalidWebhookSignatureError
        # 2. payment_event_repo.exists_by_provider_event('robokassa', str(inv_id))
        #    → если True: return f"OK{inv_id}" (уже обработано)
        # 3. payment_event_repo.create(...)
        # 4. payment_repo.get_by_inv_id(inv_id) → payment
        # 5. if payment.status == COMPLETED → return f"OK{inv_id}"
        # 6. UPDATE payment {status=completed, completed_at=now()}
        # 7. subscription_service.activate_or_extend(user_id, plan)
        # 8. token_service.get_or_create(user_id)
        # 9. provisioning_service.schedule_all_nodes(user_id, expires_at)
        # 10. audit_log
        # 11. return f"OK{inv_id}"
        ...
```

### ProvisioningService (backend/app/services/provisioning_service.py)

```python
class ProvisioningService:
    async def schedule_all_nodes(
        self, user_id: UUID, expires_at: datetime | None,
        operation: JobOperation = None  # auto-detect: create vs update_expiry
    ) -> list[ProvisioningJob]:
        nodes = await self._node_repo.list_active()
        jobs = []
        for node in nodes:
            client = await self._client_repo.get_for_user_node(user_id, node.id)
            op = JobOperation.CREATE if not client else JobOperation.UPDATE_EXPIRY
            job = ProvisioningJob(
                user_id=user_id, node_id=node.id,
                operation=op,
                payload={"expires_at": expires_at.isoformat() if expires_at else None},
            )
            jobs.append(await self._prov_repo.save(job))
        return jobs

    async def reset_stale(self) -> int:
        # Вызывается из Internal API при старте Provisioner
        stale = await self._prov_repo.list_stale()
        for job in stale:
            job.status = JobStatus.PENDING
            job.started_at = None
            await self._prov_repo.save(job)
        return len(stale)
```

### Robokassa Adapter (backend/app/adapters/robokassa.py)

```python
# MD5(login:amount:inv_id:password1) — для invoice URL
def build_invoice_url(inv_id, amount_kopecks, description) -> str: ...

# MD5(amount:inv_id:password2) — для webhook verification
def verify_webhook_signature(out_sum, inv_id, signature, password2) -> bool: ...
# Формат: MD5(f"{out_sum}:{inv_id}:{password2}").upper()
# При несоответствии — raise InvalidWebhookSignatureError
```

### API Endpoints

Подключить роутеры в `app/api/v1/router.py` и `app/api/internal/router.py`.

Формат handler:
```python
@router.post("/users", response_model=UserResponse)
async def create_user(body: CreateUserRequest, session: SessionDep) -> UserResponse:
    service = UserService(session)
    async with session.begin():
        user = await service.upsert(body.telegram_id, body.username, body.full_name)
        token = await TokenService(session).get_or_create(user.id)
    return UserResponse.model_validate(user)
```

---

## 8. Правила разработки

### Архитектурные (нельзя нарушать)

1. **Backend не вызывает 3x-ui напрямую.** Только Provisioner.
2. **Только Backend пишет в PostgreSQL.** Никаких прямых SQL-запросов из Provisioner или других сервисов.
3. **Сервисы общаются только через HTTP.** Нет shared Python imports между `backend/`, `provisioner/`, `telegram_bot/`, `sub_hub/`.
4. **VPN-трафик не проходит через Core Server.**
5. **PostgreSQL побеждает при reconciliation.** Состояние в PostgreSQL — правда.

### Слои кода (нельзя смешивать)

```
api/ → только HTTP: парсинг запроса, вызов service, формирование ответа
       НЕ знает о repositories, SQL, моделях SQLAlchemy

services/ → только бизнес-логика: проверки, транзакции, оркестрация
            НЕ знает о HTTP, Pydantic Response schemas
            НЕ содержит SQL-запросов

repositories/ → только SQL: SELECT/INSERT/UPDATE/DELETE
                НЕ содержит бизнес-логики
                НЕ управляет транзакциями (не вызывает commit)
```

### Git / Коммиты

Conventional Commits: `тип(компонент): описание на русском`

```
feat(backend): реализовать UserService и PaymentService
fix(backend): исправить ideopotency_key в process_webhook
test(backend): добавить тесты UserService
docs(backend): обновить backend.md после реализации API
```

После каждого завершённого этапа:
1. Запустить тесты: `.venv/bin/pytest tests/ -v`
2. Обновить документацию при изменении интерфейсов
3. Атомарный коммит: `git add <конкретные файлы> && git commit -m "..."`
4. Push: `git push origin main`

Никогда не коммитить: `.env`, пароли, ключи, `*.pyc`, `__pycache__/`.

### Запуск тестов

```bash
cd backend

# Запустить PostgreSQL для тестов (Docker)
docker run --rm -d \
  --name balagan_test_pg \
  -e POSTGRES_USER=balagan \
  -e POSTGRES_PASSWORD=testpassword \
  -e POSTGRES_DB=balagan \
  -p 15432:5432 \
  postgres:16-alpine

sleep 3

# Запустить тесты
TEST_DATABASE_URL="postgresql+asyncpg://balagan:testpassword@127.0.0.1:15432/balagan" \
  .venv/bin/pytest tests/integration/ -v

# Остановить PostgreSQL
docker stop balagan_test_pg
```

---

## 9. Известные проблемы и технический долг

### Технический долг

| Пункт | Описание | Приоритет |
|---|---|---|
| Internal API не реализован | Provisioner и Sub Hub пока не могут обращаться к Backend через `/internal/v1/*`. | Высокий |
| `api/v1/router.py` — пусто | Все роутеры закомментированы. Подключить после реализации endpoints. | Высокий |
| `updated_at` не обновляется | `onupdate=func.now()` в SQLAlchemy работает только через ORM. При UPDATE через raw SQL — не обновится. Решение: явно обновлять `updated_at = datetime.now(tz=UTC)` в репозиториях. | Средний |
| Нет Dockerfile | Backend не упакован. Нужен до deploy. | Высокий |
| Нет docker-compose.yml | Нельзя запустить на Core Server. | Высокий |
| Нет migration на prod | `alembic upgrade head` на Core Server ещё не выполнялось. | Высокий |

### Отложенные решения

- **Rate limiting** — не реализован. На Robokassa endpoint нужен rate limit во избежание спама. Добавить в Nginx или через middleware.
- **Retry Robokassa** — если webhook пришёл до записи payment в БД (race condition). Текущий план: если payment не найден по inv_id — вернуть ошибку (Robokassa повторит).
- **VPN node health check** — Provisioner не проверяет доступность ноды перед операцией. Если нода упала, job уйдёт в failed после 3 попыток.
- **Telegram notifications** — уведомление об истечении подписки (за 3 дня, за 1 день). Не реализовано.

### Места требующие особого внимания

1. **Robokassa InvId**: `payments.inv_id` — BIGINT GENERATED ALWAYS AS IDENTITY. При создании Payment через ORM, `inv_id` нельзя установить вручную (GENERATED ALWAYS). После `flush()` + `refresh()` — читать `payment.inv_id` для передачи Robokassa.

2. **UUID ротация в 3x-ui**: После каждого `update` клиента в 3x-ui — UUID меняется. Provisioner обязан читать новый UUID из ответа и обновлять `vpn_clients.xray_uuid` через `PATCH /internal/v1/vpn-clients/{id}`.

3. **Partial unique index для subscription_tokens**: `WHERE is_active = TRUE`. При ревокации токена: сначала `is_active = False`, затем создать новый. Нельзя иметь два активных токена на одного пользователя.

4. **Webhook идемпотентность**: `payment_events.UNIQUE(provider, provider_event_id)`. Всегда проверять через `exists_by_provider_event()` перед обработкой. Если событие уже есть — вернуть `OK{inv_id}` без повторной обработки.

5. **Транзакции в services**: Все бизнес-операции в одной транзакции. Пример: `activate_or_extend` + `schedule_all_nodes` — одна транзакция. Если `schedule_all_nodes` упадёт — подписка тоже откатится.

---

## 10. Критерии готовности к Production

### MVP (дедлайн 10 июля 2026)

- [ ] Backend полностью реализован (Internal API + Docker + deployment)
- [ ] `alembic upgrade head` выполнено на Core Server
- [ ] Provisioner реализован и запущен на Core Server
- [ ] Telegram Bot реализован
- [ ] Хотя бы одна VPN-нода зарегистрирована в `vpn_nodes`
- [ ] Subscription Hub реализован
- [ ] Nginx с TLS настроен
- [ ] End-to-end тест: `/start` → `/buy` → Robokassa → VPN конфиг → подключение

### Production-ready (после MVP)

- [ ] Все integration тесты зелёные
- [ ] Нет секретов в коде и git
- [ ] `.env` на Core Server с реальными значениями (не в репозитории)
- [ ] Docker Compose запускается чисто: `docker compose up -d`
- [ ] `backup.sh` — автоматический бэкап PostgreSQL (cron ночью)
- [ ] `health_check.sh` — проверка всех сервисов
- [ ] Логирование в файлы (не только stdout)
- [ ] Мониторинг: uptime Core Server, PostgreSQL, Provisioner

---

## Быстрый старт для нового разработчика

```bash
# Клонировать и настроить
git clone git@github.com:Tim2la/BALAGAN-STUFF.git
cd BALAGAN-STUFF/backend
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# Создать .env (скопировать .env.example и заполнить)
cp .env.example .env
# Отредактировать DATABASE_URL, ROBOKASSA_* и т.д.

# Запустить тестовый PostgreSQL
docker run --rm -d --name pg_test \
  -e POSTGRES_USER=balagan -e POSTGRES_PASSWORD=testpassword \
  -e POSTGRES_DB=balagan -p 15432:5432 postgres:16-alpine
sleep 3

# Применить миграцию
DATABASE_URL="postgresql+asyncpg://balagan:testpassword@127.0.0.1:15432/balagan" \
  .venv/bin/alembic upgrade head

# Запустить тесты
TEST_DATABASE_URL="postgresql+asyncpg://balagan:testpassword@127.0.0.1:15432/balagan" \
  .venv/bin/pytest tests/integration/ -v

# Запустить Backend локально
DATABASE_URL="postgresql+asyncpg://balagan:testpassword@127.0.0.1:15432/balagan" \
  .venv/bin/uvicorn app.main:app --reload

# Документация: http://127.0.0.1:8000/docs
# Health: http://127.0.0.1:8000/health
```

---

## Справочник: ключевые файлы

| Вопрос | Файл |
|---|---|
| Схема PostgreSQL (SQL) | `docs/database.md` |
| Backend API эндпоинты | `docs/backend.md` |
| Как работает Provisioner | `docs/provisioner.md` |
| Платежи Robokassa | `docs/payments.md` |
| VPN-ноды и 3x-ui | `docs/vpn.md` |
| Archive (IPs нод, старые данные) | `docs/archive/old-infra-nodes.md` |
| SQLAlchemy модели | `backend/app/db/models.py` |
| Alembic миграция | `backend/migrations/versions/0001_initial.py` |
| Repository implementations | `backend/app/db/repositories/` |
| Domain enums | `backend/app/domain/enums.py` |
| Domain exceptions | `backend/app/domain/exceptions.py` |
| Тесты (репозитории) | `backend/tests/integration/` |
| ADR | `docs/adr/000*.md` |
