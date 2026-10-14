# Backend BALAGAN

## Допуск устройств в актуальном Core control-plane

Публичные `GET /subscription/{token}` и `/subscriptions/{token}` требуют
`X-HWID`. Core атомарно учитывает различные HWID; лимит записан в
`subscriptions.device_limit` (2/5/10 для новой покупки, 5 для старой, 3 для
family). При заполненном лимите новый HWID получает `403 device_limit_reached`
без регистрации; уже записанные устройства продолжают получать конфиг.
Подписка не блокируется, `user.disable` не создаётся.
На msk1 тот же допуск запрашивается Node Agent по mTLS WSS перед выдачей
локальной реплики. Без Core/WSS ответ `503`, без HWID — `428`.
`GET /api/v1/subscriptions/{id}` показывает `device_count`, лимит и дату
первого превышения без самих идентификаторов. Защищённый
`GET /api/v1/subscriptions/device-overages` возвращает исторические активные
превышения, созданные до ADR 0031. Защищённый
`POST /api/v1/subscriptions/{id}/devices/reset` удаляет HWID только выбранной
активной подписки, оставляя токен и VPN UUID прежними. Старый admin API
`unblock-devices` оставлен только для ранее
установленной ручной/legacy-блокировки и не вызывается при превышении.

Billing отдаёт 18 новых планов с `device_limit` и привязывает платное продление
к конкретному `subscription_id`: `POST /api/v1/orders/renewal` и
`GET /api/v1/customers/{telegram_id}/subscriptions/{subscription_id}/renewal-plans`.
Старый тариф продлевается по прежней цене только для помеченной
`legacy_pricing` подписки, всегда с лимитом 5. Новые подписки сохраняют при
продлении выбранные 2/5/10 устройств. Список подписок Billing дополняется
`device_count` и `device_limit_exceeded` из пакетного защищённого Core API
`POST /api/v1/subscriptions/device-usage`; при сбое Core счётчик неизвестен.
Владелец может сбросить счётчик через
`POST /api/v1/customers/{telegram_id}/subscriptions/{id}/devices/reset` в Billing:
проверяются принадлежность, активность и срок; при сбое Core возвращается 503.

Billing каждые пять секунд сверяет с Core только исторические превышения,
предоставляет раздел «Нарушители» и напоминает администраторам о них до
сброса/перевыпуска. Новые сверхлимитные HWID не регистрируются, поэтому новых
нарушений этого типа не возникает. Перевыпуск запускается администратором для
активной платной подписки после поиска по Telegram ID или `@username`:
`POST /internal/v1/admin/subscriptions/{id}/reissue`. Durable job создаёт
замену в Core, ждёт `delivery-check` и подтверждение edge, затем запускает
пятиминутный переход и отправляет клиенту новый URL. Старая ссылка отдаёт
старые конфиги до конца перехода, после чего токен отзывается, ноды получают
`user.disable`, а edge — `subscription.delete`. Подписка с остатком срока
меньше пяти минут отклоняется; family-подписки не перевыпускаются этим путём.


## Административный refresh актуального Core

Billing проверяет `customers.is_admin` и вызывает защищённые ключом Core API
`POST /api/v1/maintenance/refresh-jobs` и
`GET /api/v1/maintenance/refresh-jobs/{job_id}`. Первый принимает
`scope=admins|all`, Telegram ID оператора и список текущих администраторов
Billing. `admins` включает только активные личные подписки этих аккаунтов;
`all` — все активные, включая family. Ответ `202` содержит `job_id`, `total`,
`processed`, `skipped`, `status`, прогресс нод и edge-реплики; второй
одновременный запуск даёт `409`. Состояние `complete` подтверждает успешный
результат команд от всех целевых нод и совпадение опубликованных тел подписок
с манифестом настроенной edge-реплики. Неуспешные/просроченные команды дают
`failed`, а не ложный успех. Приостановленные подписки не затрагиваются.

## Family API в актуальном Core control-plane

Отдельный контейнер `family_bot` вызывает scoped API Core с заголовком
`X-Family-Key` (не `X-Admin-Key`) и обязательным
`X-Family-Admin-Id` (положительный Telegram ID оператора):

- `POST /api/v1/family/subscriptions` с `label` создаёт бессрочную подписку
  класса `regions`, сохраняет её владельца и возвращает индивидуальную ссылку;
- `GET /api/v1/family/subscriptions` возвращает семейные метки, статусы и
  ссылки только текущего оператора, если токены сохранились в зашифрованном виде;
- `GET /api/v1/family/subscriptions/{id}` открывает одну свою подписку;
  чужой, отсутствующий или обычный ID возвращает `404`;
- `POST /api/v1/family/subscriptions/{id}/revoke` отзывает токен и ставит
  durable-команды удаления клиентов и edge-реплики только для своей подписки.

Бот берёт ID из `message.from_user.id` / `callback_query.from_user.id` после
проверки allowlist, а не из текста или callback data. Core доверяет атрибуции
этого сервисного клиента после проверки `X-Family-Key`; один заголовок ID без
ключа не даёт доступа. Чужие ID, обычные подписки и family без владельца при
отзыве возвращают одинаковый `404`. Пропущенный или некорректный ID оператора
отклоняется без изменения состояния. Метки уникальны среди активных family
подписок одного владельца, а не глобально.

API не принимает произвольный HTTP-заголовок или access tier от бота.
Стандартные платные API и Billing не могут создать `kind=family`.

FastAPI-приложение. Единственный Source of Truth.  
Порт: `8000` (localhost, доступ через Nginx).

---

## Структура

```
backend/
├── app/
│   ├── main.py                  ← FastAPI: create_app(), lifespan, подключение роутеров
│   ├── config.py                ← pydantic-settings: Settings, get_settings()
│   ├── scheduler.py             ← asyncio task: expiry cron каждые 5 минут
│   │
│   ├── api/
│   │   ├── deps.py              ← Depends: get_session, get_settings
│   │   ├── service_deps.py      ← Depends для Service Layer
│   │   ├── schemas.py           ← Pydantic Request/Response DTO
│   │   ├── errors.py            ← централизованные exception handlers
│   │   ├── v1/
│   │   │   ├── router.py        ← APIRouter, include всех v1 роутеров
│   │   │   ├── users.py         ← POST /users, GET /users/{telegram_id}
│   │   │   ├── plans.py         ← GET /plans
│   │   │   ├── subscriptions.py ← GET /users/{telegram_id}/subscription
│   │   │   ├── payments.py      ← POST /payments/initiate
│   │   │   └── tokens.py        ← GET /users/{telegram_id}/token
│   │   ├── internal/
│   │   │   ├── router.py
│   │   │   ├── provisioner.py   ← jobs, vpn-clients, stale
│   │   │   └── sub_hub.py       ← subscription-bundle
│   │   └── webhooks/
│   │       └── robokassa.py     ← POST /webhooks/robokassa
│   │
│   ├── services/
│   │   ├── user_service.py          ← upsert, get_by_telegram_id, ban
│   │   ├── subscription_service.py  ← activate_or_extend, expire_batch, get_active
│   │   ├── payment_service.py       ← initiate, process_webhook
│   │   ├── plan_service.py          ← list_active, get_by_code
│   │   ├── provisioning_service.py  ← schedule_all_nodes, reset_stale
│   │   └── token_service.py         ← get_or_create, revoke, get_bundle
│   │
│   ├── db/
│   │   ├── models.py            ← все SQLAlchemy Mapped-модели (10 таблиц)
│   │   ├── session.py           ← async_engine, AsyncSessionLocal, get_session()
│   │   └── repositories/
│   │       ├── base.py                  ← BaseRepository: get, list, save, delete
│   │       ├── user_repo.py
│   │       ├── plan_repo.py
│   │       ├── subscription_repo.py
│   │       ├── payment_repo.py
│   │       ├── payment_event_repo.py
│   │       ├── vpn_node_repo.py
│   │       ├── vpn_client_repo.py
│   │       ├── subscription_token_repo.py
│   │       └── provisioning_repo.py
│   │
│   ├── adapters/
│   │   └── robokassa.py         ← build_invoice_url(), verify_webhook_signature()
│   │
│   └── domain/
│       ├── enums.py             ← Python-enum копии DB-enum'ов
│       └── exceptions.py        ← доменные исключения: UserBannedError, etc.
│
├── migrations/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
│       └── 0001_initial.py
│
├── tests/
│   ├── unit/
│   ├── integration/
│   └── e2e/
│
├── Dockerfile
├── pyproject.toml
└── alembic.ini
```

---

## API-эндпоинты

### Health

| Метод | Путь | Описание |
|---|---|---|
| GET | /health | Проверка доступности Backend |

### API v1 (для Telegram Bot)

| Метод | Путь | Описание |
|---|---|---|
| POST | /api/v1/users | Создать/обновить пользователя (upsert по telegram_id) |
| GET | /api/v1/users/{telegram_id} | Получить пользователя |
| GET | /api/v1/users/{telegram_id}/subscription | Статус активной подписки |
| GET | /api/v1/users/{telegram_id}/token | Subscription-токен для Sub Hub |
| POST | /api/v1/users/{telegram_id}/token/reissue | Перевыпустить subscription-токен |
| GET | /api/v1/plans | Список активных тарифов; с `telegram_id` включает цену выбранного скидочного промокода |
| POST | /api/v1/payments/initiate | Создать счёт → Robokassa URL |

### Internal API (для Provisioner)

| Метод | Путь | Описание |
|---|---|---|
| GET | /internal/v1/jobs/pending | Список pending задач (limit=N) |
| GET | /internal/v1/jobs/stale | Задачи in_progress старше 10 минут |
| PATCH | /internal/v1/jobs/{id} | Обновить статус, started_at, completed_at, error |
| GET | /internal/v1/vpn-clients/active | Все активные клиенты для ноды (?node_id=) |
| PATCH | /internal/v1/vpn-clients/{id} | Обновить xray_uuid, is_enabled, last_synced_at |

### Internal API (для Sub Hub)

| Метод | Путь | Описание |
|---|---|---|
| GET | /internal/v1/subscription-bundle/{token} | Данные для построения VLESS URI |

### Webhooks

| Метод | Путь | Описание |
|---|---|---|
| POST | /webhooks/robokassa | ResultURL от Robokassa |

---

## Слои архитектуры

```
HTTP Request
    ↓
api/v1/*.py          ← парсинг HTTP, Pydantic-схемы, Depends, вызов service
    ↓                  НЕ знает о repositories, SQL, моделях SQLAlchemy
services/*.py        ← бизнес-логика, транзакции, оркестрация
    ↓                  НЕ знает о HTTP, Pydantic Response
db/repositories/*.py ← SELECT/INSERT/UPDATE/DELETE через AsyncSession
    ↓                  НЕ знает о бизнес-правилах
db/models.py         ← SQLAlchemy Mapped → таблицы PostgreSQL
    ↓
PostgreSQL
```

Правило: слой N не импортирует из слоя N+2. `api/` никогда не импортирует `repositories/`.

### API Layer

Реализован поверх Service Layer:

- API валидирует входные данные через Pydantic DTO.
- API вызывает только Service Layer через dependency injection.
- API не импортирует repositories и не содержит SQL.
- Ошибки домена (`UserNotFoundError`, `PlanNotFoundError`, `UserBannedError`,
  `InvalidWebhookSignatureError` и др.) конвертируются централизованно в JSON:

```json
{
  "error": {
    "code": "plan_not_found",
    "message": "active plan code='missing' not found"
  }
}
```

OpenAPI доступен по `/openapi.json`, Swagger UI — `/docs`.

---

## Фоновый планировщик (scheduler.py)

Запускается в `lifespan` FastAPI-приложения:

```
Каждые 5 минут:
  subscription_service.expire_batch():
    SELECT subscriptions WHERE status='active' AND expires_at < now()
    
    Для каждой истёкшей:
      UPDATE subscription { status='expired' }
      provisioning_service.schedule_all_nodes(user_id, operation=disable)
      audit_log { action='subscription.expired' }
```

---

## Правила

- Backend не вызывает 3x-ui напрямую. Никогда.
- Backend не знает xray_uuid клиента до тех пор, пока Provisioner не сообщит.
- `provisioning_service` только создаёт задачи в очереди — не выполняет их.
- Все денежные суммы в копейках (INTEGER, не FLOAT, не Decimal в БД).
- Webhook-идемпотентность: `payment_events` UNIQUE(provider, provider_event_id).
- Robokassa InvId — integer (`payments.inv_id`, GENERATED ALWAYS AS IDENTITY).
- Один активный токен на пользователя (partial unique index WHERE is_active=TRUE).
