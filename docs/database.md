# База данных BALAGAN

С 11 октября 2026 Core/Billing используют отдельные runtime-роли без владения
объектами и суперправ. Миграции выполняются отдельными ролями; прикладная схема
и данные при A03 не менялись. Права финансовой выгрузки сохранены.
Подробности: [database-role-isolation.md](database-role-isolation.md),
[ADR 0027](adr/0027-database-role-isolation.md).

Миграция Core `0017` добавляет индекс
`ix_command_outbox_ready(status, available_at, command_id)` для ограниченной
выборки новых команд и повторов. В PostgreSQL индекс создаётся конкурентно,
без длительной блокировки записи в очередь. Существующие команды и результаты
миграция не удаляет.

Миграция Core `0018` добавляет `subscriptions.device_blocked_at` (отдельно от
платёжного `status`) и `subscription_devices`: `subscription_id`,
`hwid_digest VARCHAR(64)`, временные метки и уникальность пары
`(subscription_id, hwid_digest)`. Сырой HWID не хранится; digest — HMAC-SHA-256
с доменным разделителем, ID подписки и ключом Core. Блокировка строки
`subscriptions` сериализует конкурентную регистрацию устройств и обнаружение
превышения лимита в
PostgreSQL. Миграцию выполняет миграционная роль, а не Core runtime.

Core `0019` добавляет `subscriptions.device_limit` (1–10): существующим
обычным подпискам, включая истёкшие, назначает 5; family остаётся 3.
Billing `billing_0016` добавляет лимит в `plans`, `orders`, `subscriptions` и
`subscriptions.legacy_pricing`. Все существующие строки Billing получают
лимит 5 и льготу на продление только этой подписки; новые заказы сохраняют
лимит плана, новые подписки получают `legacy_pricing=false`.

Core `0020` добавляет `device_limit_exceeded_at`, ссылку на новую подписку
`replacement_subscription_id` и срок прекращения старой
`replacement_retire_at`. Ранее зарегистрированные сверхлимитные HWID остаются
до самостоятельного сброса; дата первого исторического превышения сохраняется
до сброса. Новые сверхлимитные HWID не записываются. Уникальность
ссылки на замену и блокировка строки старой подписки защищают от повторного
создания при retry. Billing `billing_0017` добавляет `subscription_reissues`
с состоянием, lease и идентификаторами новой подписки, а также nullable
`notifications.dedup_key` для немедленных и ежедневных уведомлений. Старые
строки подписок не удаляются; после перевыпуска Billing помечает старую
`replaced` и скрывает её из пользовательских списков.

Миграция Core `0016` создаёт `refresh_jobs`: область действия (`admins` или
`all`), Telegram ID оператора, снимок ID активных подписок, текущий индекс,
число пропусков, ID команд этого задания, подтверждённые репликой ID и время
завершения. Уникальное nullable-поле `active_slot`
разрешает только одно незавершённое массовое задание. Worker коммитит прогресс
и команды outbox в одной транзакции на подписку; после рестарта продолжает со
следующего индекса. `complete` выставляется только после успешных команд нод
и проверки тел подписок по манифесту реплики. Токены и URI в этой таблице не
хранятся.

> Актуальная схема Core control-plane находится в
> `core/control-plane/migrations/versions/` и SQLAlchemy-моделях. Миграция
> 0012 добавляет nullable `subscription_tokens.encrypted_token`, которое
> остаётся NULL для старых токенов. Репликация использует имеющийся
> `token_hash`, без plaintext токена и без новой таблицы в Core PostgreSQL.
> Миграция 0013 индексирует поиск последней команды репликации.

Миграция Core 0014 добавляет к актуальной таблице `subscriptions` поля
`kind VARCHAR(16) NOT NULL DEFAULT 'regular'` и nullable
`family_label VARCHAR(80)`. Только `kind='family'` может иметь непустую
семейную метку. Для family `expires_at IS NULL`, `access_tier='regions'`;
все существующие строки остаются `regular`. Исходный token новой семейной
подписки хранится в существующем `subscription_tokens.encrypted_token`.
Обычная Billing-БД семейных строк не создаёт.

Миграция Core 0015 добавляет nullable
`family_owner_telegram_id BIGINT` в `subscriptions`. Для обычных подписок он
всегда NULL; для новых family обязателен положительный ID автора.
Уникальный индекс активных меток теперь включает владельца; отдельный индекс
ускоряет выборку его подписок. Telegram ID владельца не меняет VPN credentials,
публичный токен, HTTP-заголовки или Billing.

Для существующих family требуется явное назначение владельца:
`alembic -x family_legacy_owner_telegram_id=ADMIN_ID upgrade head`.
Значение задаёт оператор по согласованному распределению; все существующие
family (включая отозванные) получают этот ID. Если такие записи есть, а параметр
не задан или некорректен, миграция останавливается до изменений схемы.
При пустой family-таблице параметр не нужен. Nullable оставлен для обычных
подписок и безопасного скрытия исторических строк без владельца; API их не
выдаёт и не позволяет отзывать. Откат к глобальной уникальности меток невозможен
без устранения одинаковых активных меток разных владельцев.

PostgreSQL 16 на Core Server. Доступна только на `127.0.0.1:5432`.  
База: `balagan`, пользователь: `balagan`.

> Актуальный production runtime использует также отдельную БД
> `balagan_billing`. Её таблица `partners` и поля атрибуции `customers` описаны
> в `docs/affiliate.md`, а скидочные промокоды и снимок цены order — в
> `core/billing/DATA_MODEL.md`. Актуальные изменения вводятся миграциями Billing,
> включая `billing_0012`; раздел ниже сохраняет историческую схему старого
> Backend.

### Актуальная таблица `inbound_instances` в production Core

Управляемые оператором поля выдачи отделены от технического состояния ноды:

- `name VARCHAR(256) NOT NULL` — точное имя профиля в клиентском приложении;
  пустое значение включает совместимый автоматический fallback;
- `status BOOLEAN NOT NULL DEFAULT TRUE` — `TRUE` публикует inbound, `FALSE`
  скрывает его из клиентских ссылок, но его клиенты и готовые
  конфиги сохраняются;
- `runtime_status VARCHAR(16) NOT NULL` — технический статус из capability
  report (`ready`/`offline` и т. п.), оператором для управления выдачей не
  используется.

Изменение `name` или `status` действует при следующем HTTP-обновлении
подписки и не требует ротации subscription token либо client UUID. Схема
вводится миграциями Core `0009_manage_inbound_presentation.py` и
`0010_boolean_inbound_status.py`. Порядок подписки хранится в `order_id` и
вводится миграцией `0011_inbound_order_id.py`; его можно менять вручную в базе,
а при совпадении используется детерминированная сортировка по `name`,
`client_configs.id` и техническим полям.

---

## ENUMs

```sql
CREATE TYPE subscription_status AS ENUM ('active','expired','paused','cancelled');
CREATE TYPE payment_status       AS ENUM ('pending','completed','failed','refunded');
CREATE TYPE payment_provider     AS ENUM ('robokassa','admin_grant');
CREATE TYPE job_operation        AS ENUM ('create','update_expiry','enable','disable','delete','sync');
CREATE TYPE job_status           AS ENUM ('pending','in_progress','completed','failed','cancelled');
```

---

## Таблицы

### users

```sql
CREATE TABLE users (
    id          UUID    PRIMARY KEY DEFAULT gen_random_uuid(),
    telegram_id BIGINT  NOT NULL,
    username    TEXT,
    full_name   TEXT,
    is_banned   BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_users_telegram_id UNIQUE (telegram_id)
);
CREATE INDEX idx_users_telegram_id ON users(telegram_id);
```

### plans

```sql
CREATE TABLE plans (
    id            UUID    PRIMARY KEY DEFAULT gen_random_uuid(),
    code          TEXT    NOT NULL,
    display_name  TEXT    NOT NULL,
    duration_days INTEGER NOT NULL,
    price_kopecks INTEGER NOT NULL,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order    INTEGER NOT NULL DEFAULT 0,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_plans_code      UNIQUE (code),
    CONSTRAINT chk_plans_duration CHECK (duration_days > 0),
    CONSTRAINT chk_plans_price    CHECK (price_kopecks > 0)
);
```

Начальные данные (infra/postgres/init.sql):

| code | display_name | duration_days | price_kopecks |
|---|---|---|---|
| m1 | 1 месяц | 30 | 20000 |
| m3 | 3 месяца | 90 | 45000 |
| m12 | 12 месяцев | 365 | 150000 |

### subscriptions

```sql
CREATE TABLE subscriptions (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    plan_id    UUID          REFERENCES plans(id) ON DELETE RESTRICT,
    status     subscription_status NOT NULL DEFAULT 'active',
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Один активный абонемент на пользователя
CREATE UNIQUE INDEX uq_subscriptions_one_active
    ON subscriptions(user_id) WHERE status = 'active';

CREATE INDEX idx_subscriptions_user_id ON subscriptions(user_id);
CREATE INDEX idx_subscriptions_status  ON subscriptions(status);
CREATE INDEX idx_subscriptions_expires ON subscriptions(expires_at)
    WHERE status = 'active';
```

### payments

> `inv_id` — целочисленный идентификатор для Robokassa (InvId).
> Robokassa требует integer, UUID нельзя передать напрямую.
> `GENERATED ALWAYS AS IDENTITY` — автоинкремент, гарантирует уникальность.

```sql
CREATE TABLE payments (
    id                  UUID    PRIMARY KEY DEFAULT gen_random_uuid(),
    inv_id              BIGINT  GENERATED ALWAYS AS IDENTITY,
    user_id             UUID    NOT NULL REFERENCES users(id)          ON DELETE RESTRICT,
    subscription_id     UUID             REFERENCES subscriptions(id)  ON DELETE SET NULL,
    plan_id             UUID    NOT NULL REFERENCES plans(id)          ON DELETE RESTRICT,
    provider            payment_provider NOT NULL,
    status              payment_status   NOT NULL DEFAULT 'pending',
    amount_kopecks      INTEGER NOT NULL,
    currency            TEXT    NOT NULL DEFAULT 'RUB',
    idempotency_key     TEXT    NOT NULL,
    provider_payment_id TEXT,
    meta                JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at        TIMESTAMPTZ,
    CONSTRAINT uq_payments_idempotency UNIQUE (idempotency_key),
    CONSTRAINT uq_payments_inv_id      UNIQUE (inv_id),
    CONSTRAINT chk_payments_amount     CHECK (amount_kopecks >= 0)
);
CREATE INDEX idx_payments_user_id ON payments(user_id);
CREATE INDEX idx_payments_status  ON payments(status);
CREATE INDEX idx_payments_inv_id  ON payments(inv_id);
```

### payment_events

```sql
CREATE TABLE payment_events (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    payment_id        UUID REFERENCES payments(id) ON DELETE SET NULL,
    provider          TEXT NOT NULL,
    event_type        TEXT NOT NULL,
    provider_event_id TEXT,
    raw_payload       JSONB NOT NULL,
    received_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_payment_events_provider_event
        UNIQUE (provider, provider_event_id)
);
CREATE INDEX idx_payment_events_payment_id ON payment_events(payment_id);
```

### vpn_nodes

```sql
CREATE TABLE vpn_nodes (
    id               UUID    PRIMARY KEY DEFAULT gen_random_uuid(),
    name             TEXT    NOT NULL,
    display_name     TEXT    NOT NULL,
    host             TEXT    NOT NULL,
    xray_port        INTEGER NOT NULL,
    panel_url        TEXT    NOT NULL,
    panel_inbound_id INTEGER NOT NULL,
    protocol         TEXT    NOT NULL DEFAULT 'vless',
    transport        TEXT    NOT NULL DEFAULT 'tcp',
    tls_type         TEXT    NOT NULL DEFAULT 'reality',
    reality_pbk      TEXT    NOT NULL,
    reality_sid      TEXT    NOT NULL,
    reality_sni      TEXT    NOT NULL DEFAULT 'www.microsoft.com',
    reality_fp       TEXT    NOT NULL DEFAULT 'chrome',
    flow             TEXT    NOT NULL DEFAULT 'xtls-rprx-vision',
    limit_ip         INTEGER NOT NULL DEFAULT 2,
    is_active        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_vpn_nodes_name UNIQUE (name)
);
```

### vpn_clients

```sql
CREATE TABLE vpn_clients (
    id             UUID    PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id        UUID    NOT NULL REFERENCES users(id)     ON DELETE RESTRICT,
    node_id        UUID    NOT NULL REFERENCES vpn_nodes(id) ON DELETE RESTRICT,
    xray_uuid      TEXT    NOT NULL,
    xray_email     TEXT    NOT NULL,   -- {user_id}@balagan.vpn, стабильный идентификатор
    is_enabled     BOOLEAN NOT NULL DEFAULT TRUE,
    expires_at     TIMESTAMPTZ,        -- зеркало subscription.expires_at
    last_synced_at TIMESTAMPTZ,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_vpn_clients_user_node UNIQUE (user_id, node_id)
);
CREATE INDEX idx_vpn_clients_user_id ON vpn_clients(user_id);
CREATE INDEX idx_vpn_clients_node_id ON vpn_clients(node_id);
```

### subscription_tokens

> `UNIQUE(user_id)` здесь не используется намеренно.
> Используется partial unique index `WHERE is_active = TRUE`,
> чтобы хранить историю токенов после ревокации.

```sql
CREATE TABLE subscription_tokens (
    id         UUID    PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID    NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token      TEXT    NOT NULL,
    is_active  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at TIMESTAMPTZ,
    CONSTRAINT uq_subscription_tokens_value UNIQUE (token)
);

-- Один активный токен на пользователя
CREATE UNIQUE INDEX uq_subscription_tokens_active_per_user
    ON subscription_tokens(user_id) WHERE is_active = TRUE;

CREATE INDEX idx_subscription_tokens_token ON subscription_tokens(token);
```

### provisioning_jobs

```sql
CREATE TABLE provisioning_jobs (
    id            UUID    PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       UUID    NOT NULL REFERENCES users(id)     ON DELETE CASCADE,
    node_id       UUID    NOT NULL REFERENCES vpn_nodes(id) ON DELETE CASCADE,
    operation     job_operation NOT NULL,
    payload       JSONB   NOT NULL DEFAULT '{}',
    status        job_status    NOT NULL DEFAULT 'pending',
    priority      INTEGER NOT NULL DEFAULT 5,
    attempts      INTEGER NOT NULL DEFAULT 0,
    max_attempts  INTEGER NOT NULL DEFAULT 3,
    scheduled_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at    TIMESTAMPTZ,
    completed_at  TIMESTAMPTZ,
    error_message TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Provisioner берёт pending задачи: сортировка по приоритету и времени
CREATE INDEX idx_pjobs_pending
    ON provisioning_jobs(priority DESC, scheduled_at ASC)
    WHERE status = 'pending';

-- Поиск зависших задач при рестарте Provisioner
CREATE INDEX idx_pjobs_stale
    ON provisioning_jobs(started_at)
    WHERE status = 'in_progress';

CREATE INDEX idx_pjobs_node_status ON provisioning_jobs(node_id, status);
CREATE INDEX idx_pjobs_user_id     ON provisioning_jobs(user_id);
```

### audit_log

```sql
CREATE TABLE audit_log (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor       TEXT NOT NULL,    -- 'user:{telegram_id}', 'system', 'provisioner'
    action      TEXT NOT NULL,    -- 'payment.completed', 'subscription.expired'
    entity_type TEXT,
    entity_id   UUID,
    metadata    JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_log_entity ON audit_log(entity_type, entity_id);
CREATE INDEX idx_audit_log_actor  ON audit_log(actor);
CREATE INDEX idx_audit_log_ts     ON audit_log(created_at DESC);
```

---

## ER-диаграмма

```
┌──────────────────────────────────────────────────────────────────────┐
│                              USERS                                   │
│  id(PK·UUID) · telegram_id(UQ) · username · full_name · is_banned   │
└───┬──────────────────────┬──────────────────────┬────────────────────┘
    │ 1:N                  │ 1:N                  │ 1:1(active)
    ▼                      ▼                      ▼
┌──────────────┐  ┌─────────────────────┐  ┌───────────────────────┐
│ SUBSCRIPTIONS│  │      PAYMENTS       │  │  SUBSCRIPTION_TOKENS  │
│ id(PK)       │  │  id(PK)             │  │  id(PK)               │
│ user_id(FK)  │  │  inv_id(UQ·IDENT)   │  │  user_id(FK·CASCADE)  │
│ plan_id(FK)  │  │  user_id(FK)        │  │  token(UQ)            │
│ status(ENUM) │  │  subscription_id(FK)│  │  is_active            │
│ expires_at   │  │  plan_id(FK)        │  └───────────────────────┘
└──────────────┘  │  provider(ENUM)     │
                  │  status(ENUM)       │
    ┌─────────────│  amount_kopecks     │
    │             │  idempotency_key(UQ)│
    │             └──────┬──────────────┘
    │                    │ 1:N
    │                    ▼
    │          ┌─────────────────────────┐
    │          │     PAYMENT_EVENTS      │
    │          │  id(PK)                 │
    │          │  payment_id(FK·SET NULL)│
    │          │  provider               │
    │          │  provider_event_id      │ ← UNIQUE(provider, event_id)
    │          │  raw_payload(JSONB)     │
    │          └─────────────────────────┘
    │
    │   ┌────────────────────────────────────────────────┐
    │   │                   VPN_NODES                    │
    │   │  id(PK) · name(UQ) · host · xray_port         │
    │   │  panel_url · panel_inbound_id                  │
    │   │  reality_pbk · reality_sid · reality_sni       │
    │   │  limit_ip · is_active                          │
    │   └──────────────────────┬─────────────────────────┘
    │                          │
    │  N:M через vpn_clients   │  N:M через provisioning_jobs
    │  UNIQUE(user_id,node_id) │
    ▼                          ▼
┌─────────────────────────────────────────────┐
│                 VPN_CLIENTS                 │
│  id(PK)                                     │
│  user_id(FK → users    · RESTRICT)          │
│  node_id(FK → vpn_nodes· RESTRICT)          │
│  xray_uuid · xray_email · is_enabled        │
│  expires_at · last_synced_at                │
└─────────────────────────────────────────────┘

┌─────────────────────────────────────────────┐
│              PROVISIONING_JOBS              │
│  id(PK)                                     │
│  user_id(FK → users    · CASCADE)           │
│  node_id(FK → vpn_nodes· CASCADE)           │
│  operation(ENUM) · status(ENUM)             │
│  priority · attempts · scheduled_at         │
│  started_at · completed_at · error_message  │
└─────────────────────────────────────────────┘

PLANS ◄── N:1 ── SUBSCRIPTIONS
PLANS ◄── N:1 ── PAYMENTS
```

---

## ON DELETE политики

| Таблица | FK | Политика | Причина |
|---|---|---|---|
| subscriptions | user_id | RESTRICT | Нельзя удалить пользователя с историей |
| subscriptions | plan_id | RESTRICT | Нельзя удалить тариф с подписками |
| payments | user_id | RESTRICT | Финансовая история неудаляема |
| payments | subscription_id | SET NULL | Платёж сохраняется без привязки |
| payment_events | payment_id | SET NULL | Событие сохраняется для аудита |
| vpn_clients | user_id | RESTRICT | Удаление с активными нодами опасно |
| vpn_clients | node_id | RESTRICT | Сначала удалить клиентов, потом ноду |
| subscription_tokens | user_id | CASCADE | Токены без пользователя бессмысленны |
| provisioning_jobs | user_id | CASCADE | Задачи без пользователя не нужны |
| provisioning_jobs | node_id | CASCADE | Задачи без ноды не выполнимы |

---

## Индексы: сводная таблица

| Индекс | Таблица | Когда используется |
|---|---|---|
| uq_users_telegram_id | users | /start, любой запрос от бота |
| uq_subscriptions_one_active | subscriptions | Проверка "уже есть активная" |
| idx_subscriptions_expires | subscriptions | Expiry cron (каждые 5 мин) |
| uq_payments_idempotency | payments | Дедупликация запросов |
| uq_payments_inv_id | payments | Поиск по InvId из Robokassa webhook |
| uq_payment_events_provider_event | payment_events | Идемпотентность webhook |
| uq_vpn_clients_user_node | vpn_clients | Один клиент per пользователь per нода |
| uq_subscription_tokens_active_per_user | subscription_tokens | Один активный токен per пользователь |
| idx_pjobs_pending | provisioning_jobs | Provisioner забирает задачи |
| idx_pjobs_stale | provisioning_jobs | Восстановление после сбоя |
