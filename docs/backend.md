# Backend BALAGAN

FastAPI-приложение. Единственный Source of Truth.  
Порт: `8000` (localhost, доступ через Nginx).

---

## Структура

```
backend/
├── app/
│   ├── main.py              ← FastAPI factory (create_app)
│   ├── config.py            ← pydantic-settings
│   ├── api/
│   │   ├── v1/              ← публичный API (для бота)
│   │   │   ├── users.py
│   │   │   ├── plans.py
│   │   │   ├── subscriptions.py
│   │   │   └── payments.py
│   │   ├── internal/        ← внутренний API
│   │   │   ├── provisioner.py   ← jobs queue
│   │   │   └── sub_hub.py       ← subscription bundle
│   │   └── webhooks/
│   │       └── robokassa.py
│   ├── services/            ← бизнес-логика
│   │   ├── user_service.py
│   │   ├── subscription_service.py
│   │   ├── payment_service.py
│   │   ├── plan_service.py
│   │   └── provisioning_service.py
│   ├── adapters/
│   │   └── robokassa.py     ← интеграция с Robokassa
│   ├── db/
│   │   ├── models.py        ← SQLAlchemy 2.x (Mapped)
│   │   ├── session.py       ← async engine, session factory
│   │   └── repositories/
│   │       ├── user_repo.py
│   │       ├── subscription_repo.py
│   │       ├── payment_repo.py
│   │       ├── vpn_client_repo.py
│   │       ├── vpn_node_repo.py
│   │       └── provisioning_repo.py
│   └── domain/
│       ├── enums.py
│       └── events.py
├── migrations/              ← Alembic
│   ├── env.py
│   └── versions/
├── tests/
│   ├── unit/
│   ├── integration/
│   └── e2e/
├── Dockerfile
├── pyproject.toml
└── alembic.ini
```

---

## API-эндпоинты

### API v1 (для Telegram Bot)

| Метод | Путь | Описание |
|---|---|---|
| GET | /api/v1/users/{telegram_id} | Получить пользователя |
| POST | /api/v1/users | Создать/обновить пользователя |
| GET | /api/v1/plans | Список активных тарифов |
| GET | /api/v1/users/{telegram_id}/subscription | Статус подписки |
| POST | /api/v1/payments/initiate | Создать счёт (→ Robokassa URL) |

### Internal API (для Provisioner)

| Метод | Путь | Описание |
|---|---|---|
| GET | /internal/v1/jobs/pending | Список pending задач |
| PATCH | /internal/v1/jobs/{id} | Обновить статус задачи |
| PATCH | /internal/v1/vpn-clients/{id} | Обновить xray_uuid, last_synced_at |

### Internal API (для Sub Hub)

| Метод | Путь | Описание |
|---|---|---|
| GET | /internal/v1/subscription-bundle/{token} | Данные для VLESS URI |

### Webhooks

| Метод | Путь | Описание |
|---|---|---|
| POST | /webhooks/robokassa | Подтверждение оплаты от Robokassa |

---

## Слои архитектуры

```
HTTP Request
    ↓
api/v1/*.py          ← валидация запроса, вызов service
    ↓
services/*.py        ← бизнес-логика, транзакции
    ↓
db/repositories/*.py ← доступ к данным (SELECT/INSERT/UPDATE)
    ↓
db/models.py         ← SQLAlchemy ORM
    ↓
PostgreSQL
```

Правило: каждый слой знает только о следующем. `api/` не знает о `repositories/`.

---

## Правила

- Backend не вызывает 3x-ui напрямую.
- Backend не знает об xray_uuid до тех пор, пока Provisioner не сообщит.
- Provisioning_service создаёт задачи в `provisioning_jobs`, не выполняет их.
- Все денежные операции хранятся в копейках (INTEGER, не FLOAT).
- Webhook-идемпотентность через `payment_events.provider_event_id UNIQUE`.
