# База данных BALAGAN

PostgreSQL 16 на Core Server. Доступна только на `127.0.0.1:5432`.  
База: `balagan`, пользователь: `balagan`.

---

## Таблицы

### users — пользователи Telegram

```sql
CREATE TABLE users (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    telegram_id BIGINT NOT NULL,
    username    TEXT,
    full_name   TEXT,
    is_banned   BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_users_telegram_id UNIQUE (telegram_id)
);
CREATE INDEX idx_users_telegram_id ON users(telegram_id);
```

### plans — тарифные планы

```sql
CREATE TABLE plans (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code          TEXT NOT NULL,
    display_name  TEXT NOT NULL,
    duration_days INTEGER NOT NULL,
    price_kopecks INTEGER NOT NULL,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order    INTEGER NOT NULL DEFAULT 0,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_plans_code UNIQUE (code),
    CONSTRAINT chk_plans_duration CHECK (duration_days > 0),
    CONSTRAINT chk_plans_price CHECK (price_kopecks > 0)
);
```

Начальные данные (init.sql):

| code | display_name | duration_days | price_kopecks |
|---|---|---|---|
| m1 | 1 месяц | 30 | 20000 |
| m3 | 3 месяца | 90 | 45000 |
| m12 | 12 месяцев | 365 | 150000 |

### subscriptions — подписки пользователей

```sql
CREATE TYPE subscription_status AS ENUM ('active','expired','paused','cancelled');

CREATE TABLE subscriptions (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    plan_id     UUID REFERENCES plans(id) ON DELETE RESTRICT,
    status      subscription_status NOT NULL DEFAULT 'active',
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Один активный абонемент на пользователя
CREATE UNIQUE INDEX uq_subscriptions_one_active
    ON subscriptions(user_id) WHERE status = 'active';

CREATE INDEX idx_subscriptions_user_id ON subscriptions(user_id);
CREATE INDEX idx_subscriptions_status  ON subscriptions(status);
CREATE INDEX idx_subscriptions_expires ON subscriptions(expires_at)
    WHERE status = 'active';
```

### payments — платежи

```sql
CREATE TYPE payment_status   AS ENUM ('pending','completed','failed','refunded');
CREATE TYPE payment_provider AS ENUM ('robokassa','admin_grant');

CREATE TABLE payments (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id             UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    subscription_id     UUID REFERENCES subscriptions(id) ON DELETE SET NULL,
    plan_id             UUID NOT NULL REFERENCES plans(id) ON DELETE RESTRICT,
    provider            payment_provider NOT NULL,
    status              payment_status NOT NULL DEFAULT 'pending',
    amount_kopecks      INTEGER NOT NULL,
    currency            TEXT NOT NULL DEFAULT 'RUB',
    idempotency_key     TEXT NOT NULL,
    provider_payment_id TEXT,
    meta                JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at        TIMESTAMPTZ,
    CONSTRAINT uq_payments_idempotency UNIQUE (idempotency_key),
    CONSTRAINT chk_payments_amount CHECK (amount_kopecks >= 0)
);
CREATE INDEX idx_payments_user_id ON payments(user_id);
CREATE INDEX idx_payments_status  ON payments(status);
```

### payment_events — сырые webhook-события (идемпотентность)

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

### vpn_nodes — конфигурация VPN-нод

```sql
CREATE TABLE vpn_nodes (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name              TEXT NOT NULL,
    display_name      TEXT NOT NULL,
    host              TEXT NOT NULL,
    xray_port         INTEGER NOT NULL,
    panel_url         TEXT NOT NULL,
    panel_inbound_id  INTEGER NOT NULL,
    protocol          TEXT NOT NULL DEFAULT 'vless',
    transport         TEXT NOT NULL DEFAULT 'tcp',
    tls_type          TEXT NOT NULL DEFAULT 'reality',
    reality_pbk       TEXT NOT NULL,
    reality_sid       TEXT NOT NULL,
    reality_sni       TEXT NOT NULL DEFAULT 'www.microsoft.com',
    reality_fp        TEXT NOT NULL DEFAULT 'chrome',
    flow              TEXT NOT NULL DEFAULT 'xtls-rprx-vision',
    limit_ip          INTEGER NOT NULL DEFAULT 2,
    is_active         BOOLEAN NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_vpn_nodes_name UNIQUE (name)
);
```

### vpn_clients — состояние клиента на каждой ноде

```sql
CREATE TABLE vpn_clients (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    node_id         UUID NOT NULL REFERENCES vpn_nodes(id) ON DELETE RESTRICT,
    xray_uuid       TEXT NOT NULL,
    xray_email      TEXT NOT NULL,
    is_enabled      BOOLEAN NOT NULL DEFAULT TRUE,
    expires_at      TIMESTAMPTZ,
    last_synced_at  TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_vpn_clients_user_node UNIQUE (user_id, node_id)
);
CREATE INDEX idx_vpn_clients_user_id ON vpn_clients(user_id);
CREATE INDEX idx_vpn_clients_node_id ON vpn_clients(node_id);
```

### subscription_tokens — токены для Sub Hub

```sql
CREATE TABLE subscription_tokens (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token       TEXT NOT NULL,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at  TIMESTAMPTZ,
    CONSTRAINT uq_subscription_tokens_user  UNIQUE (user_id),
    CONSTRAINT uq_subscription_tokens_token UNIQUE (token)
);
CREATE INDEX idx_subscription_tokens_token ON subscription_tokens(token);
```

### provisioning_jobs — очередь задач для Provisioner

```sql
CREATE TYPE job_operation AS ENUM
    ('create','update_expiry','enable','disable','delete','sync');
CREATE TYPE job_status AS ENUM
    ('pending','in_progress','completed','failed','cancelled');

CREATE TABLE provisioning_jobs (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    node_id       UUID NOT NULL REFERENCES vpn_nodes(id) ON DELETE CASCADE,
    operation     job_operation NOT NULL,
    payload       JSONB NOT NULL DEFAULT '{}',
    status        job_status NOT NULL DEFAULT 'pending',
    priority      INTEGER NOT NULL DEFAULT 5,
    attempts      INTEGER NOT NULL DEFAULT 0,
    max_attempts  INTEGER NOT NULL DEFAULT 3,
    scheduled_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at    TIMESTAMPTZ,
    completed_at  TIMESTAMPTZ,
    error_message TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_pjobs_pending
    ON provisioning_jobs(priority DESC, scheduled_at ASC)
    WHERE status = 'pending';
CREATE INDEX idx_pjobs_node_status ON provisioning_jobs(node_id, status);
CREATE INDEX idx_pjobs_user_id     ON provisioning_jobs(user_id);
```

### audit_log — журнал событий

```sql
CREATE TABLE audit_log (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor       TEXT NOT NULL,
    action      TEXT NOT NULL,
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

## ER-диаграмма (упрощённая)

```
users ──────────────────────────────────────────────┐
  │                                                  │
  ├──► subscriptions ──► plans                      │
  │         │                                        │
  ├──► payments ──► plans                            │
  │         │                                        │
  │         └──► payment_events                      │
  │                                                  │
  ├──► vpn_clients ──► vpn_nodes                    │
  │                                                  │
  ├──► subscription_tokens                           │
  │                                                  │
  └──► provisioning_jobs ──► vpn_nodes              │
                                                     │
audit_log ───────────────────────────────────────────┘
```

---

## Индексы: сводная таблица

| Индекс | Таблица | Когда используется |
|---|---|---|
| uq_users_telegram_id | users | Поиск по telegram_id при /start |
| uq_subscriptions_one_active | subscriptions | Проверка "нет ли уже активной" |
| idx_subscriptions_expires | subscriptions | Cron-поиск истекающих |
| uq_payments_idempotency | payments | Защита от дубликатов webhook |
| uq_payment_events_provider_event | payment_events | Идемпотентность webhook |
| uq_vpn_clients_user_node | vpn_clients | Один клиент на пользователя на ноду |
| uq_subscription_tokens_token | subscription_tokens | Быстрый поиск по токену |
| idx_pjobs_pending | provisioning_jobs | Provisioner берёт pending задачи |

---

## Каскадное удаление

| Таблица | FK | Поведение |
|---|---|---|
| subscriptions | user_id | RESTRICT |
| payments | user_id, plan_id | RESTRICT |
| vpn_clients | user_id, node_id | RESTRICT |
| subscription_tokens | user_id | **CASCADE** |
| provisioning_jobs | user_id, node_id | **CASCADE** |
| payment_events | payment_id | SET NULL |
