"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-07-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# asyncpg не поддерживает несколько DDL в одном execute,
# поэтому каждая команда — отдельный вызов op.execute().


def _exec(sql: str) -> None:
    op.execute(sa.text(sql))


def upgrade() -> None:
    # ENUM types
    _exec("CREATE TYPE subscription_status AS ENUM ('active','expired','paused','cancelled')")
    _exec("CREATE TYPE payment_status AS ENUM ('pending','completed','failed','refunded')")
    _exec("CREATE TYPE payment_provider AS ENUM ('robokassa','admin_grant')")
    _exec("CREATE TYPE job_operation AS ENUM ('create','update_expiry','enable','disable','delete','sync')")
    _exec("CREATE TYPE job_status AS ENUM ('pending','in_progress','completed','failed','cancelled')")

    # users
    _exec("""
        CREATE TABLE users (
            id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
            telegram_id BIGINT      NOT NULL,
            username    TEXT,
            full_name   TEXT,
            is_banned   BOOLEAN     NOT NULL DEFAULT FALSE,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_users_telegram_id UNIQUE (telegram_id)
        )
    """)
    _exec("CREATE INDEX idx_users_telegram_id ON users(telegram_id)")

    # plans
    _exec("""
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
        )
    """)

    # subscriptions
    _exec("""
        CREATE TABLE subscriptions (
            id         UUID                PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id    UUID                NOT NULL REFERENCES users(id)  ON DELETE RESTRICT,
            plan_id    UUID                         REFERENCES plans(id)  ON DELETE RESTRICT,
            status     subscription_status NOT NULL DEFAULT 'active',
            started_at TIMESTAMPTZ         NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ         NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ         NOT NULL DEFAULT now()
        )
    """)
    _exec("CREATE UNIQUE INDEX uq_subscriptions_one_active ON subscriptions(user_id) WHERE status = 'active'")
    _exec("CREATE INDEX idx_subscriptions_user_id ON subscriptions(user_id)")
    _exec("CREATE INDEX idx_subscriptions_status  ON subscriptions(status)")
    _exec("CREATE INDEX idx_subscriptions_expires ON subscriptions(expires_at) WHERE status = 'active'")

    # payments
    _exec("""
        CREATE TABLE payments (
            id                  UUID             PRIMARY KEY DEFAULT gen_random_uuid(),
            inv_id              BIGINT           GENERATED ALWAYS AS IDENTITY,
            user_id             UUID             NOT NULL REFERENCES users(id)         ON DELETE RESTRICT,
            subscription_id     UUID                      REFERENCES subscriptions(id) ON DELETE SET NULL,
            plan_id             UUID             NOT NULL REFERENCES plans(id)         ON DELETE RESTRICT,
            provider            payment_provider NOT NULL,
            status              payment_status   NOT NULL DEFAULT 'pending',
            amount_kopecks      INTEGER          NOT NULL,
            currency            TEXT             NOT NULL DEFAULT 'RUB',
            idempotency_key     TEXT             NOT NULL,
            provider_payment_id TEXT,
            meta                JSONB,
            created_at          TIMESTAMPTZ      NOT NULL DEFAULT now(),
            completed_at        TIMESTAMPTZ,
            CONSTRAINT uq_payments_idempotency UNIQUE (idempotency_key),
            CONSTRAINT uq_payments_inv_id      UNIQUE (inv_id),
            CONSTRAINT chk_payments_amount     CHECK (amount_kopecks >= 0)
        )
    """)
    _exec("CREATE INDEX idx_payments_user_id ON payments(user_id)")
    _exec("CREATE INDEX idx_payments_status  ON payments(status)")
    _exec("CREATE INDEX idx_payments_inv_id  ON payments(inv_id)")

    # payment_events
    _exec("""
        CREATE TABLE payment_events (
            id                UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
            payment_id        UUID                 REFERENCES payments(id) ON DELETE SET NULL,
            provider          TEXT        NOT NULL,
            event_type        TEXT        NOT NULL,
            provider_event_id TEXT,
            raw_payload       JSONB       NOT NULL,
            received_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_payment_events_provider_event UNIQUE (provider, provider_event_id)
        )
    """)
    _exec("CREATE INDEX idx_payment_events_payment_id ON payment_events(payment_id)")

    # vpn_nodes
    _exec("""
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
        )
    """)

    # vpn_clients
    _exec("""
        CREATE TABLE vpn_clients (
            id             UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id        UUID        NOT NULL REFERENCES users(id)     ON DELETE RESTRICT,
            node_id        UUID        NOT NULL REFERENCES vpn_nodes(id) ON DELETE RESTRICT,
            xray_uuid      TEXT        NOT NULL,
            xray_email     TEXT        NOT NULL,
            is_enabled     BOOLEAN     NOT NULL DEFAULT TRUE,
            expires_at     TIMESTAMPTZ,
            last_synced_at TIMESTAMPTZ,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_vpn_clients_user_node UNIQUE (user_id, node_id)
        )
    """)
    _exec("CREATE INDEX idx_vpn_clients_user_id ON vpn_clients(user_id)")
    _exec("CREATE INDEX idx_vpn_clients_node_id ON vpn_clients(node_id)")

    # subscription_tokens
    _exec("""
        CREATE TABLE subscription_tokens (
            id         UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id    UUID        NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            token      TEXT        NOT NULL,
            is_active  BOOLEAN     NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            revoked_at TIMESTAMPTZ,
            CONSTRAINT uq_subscription_tokens_value UNIQUE (token)
        )
    """)
    _exec("CREATE UNIQUE INDEX uq_subscription_tokens_active_per_user ON subscription_tokens(user_id) WHERE is_active = TRUE")
    _exec("CREATE INDEX idx_subscription_tokens_token ON subscription_tokens(token)")

    # provisioning_jobs
    _exec("""
        CREATE TABLE provisioning_jobs (
            id            UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id       UUID          NOT NULL REFERENCES users(id)     ON DELETE CASCADE,
            node_id       UUID          NOT NULL REFERENCES vpn_nodes(id) ON DELETE CASCADE,
            operation     job_operation NOT NULL,
            payload       JSONB         NOT NULL DEFAULT '{}'::jsonb,
            status        job_status    NOT NULL DEFAULT 'pending',
            priority      INTEGER       NOT NULL DEFAULT 5,
            attempts      INTEGER       NOT NULL DEFAULT 0,
            max_attempts  INTEGER       NOT NULL DEFAULT 3,
            scheduled_at  TIMESTAMPTZ   NOT NULL DEFAULT now(),
            started_at    TIMESTAMPTZ,
            completed_at  TIMESTAMPTZ,
            error_message TEXT,
            created_at    TIMESTAMPTZ   NOT NULL DEFAULT now()
        )
    """)
    _exec("CREATE INDEX idx_pjobs_pending ON provisioning_jobs(priority DESC, scheduled_at ASC) WHERE status = 'pending'")
    _exec("CREATE INDEX idx_pjobs_stale ON provisioning_jobs(started_at) WHERE status = 'in_progress'")
    _exec("CREATE INDEX idx_pjobs_node_status ON provisioning_jobs(node_id, status)")
    _exec("CREATE INDEX idx_pjobs_user_id ON provisioning_jobs(user_id)")

    # audit_log
    _exec("""
        CREATE TABLE audit_log (
            id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
            actor       TEXT        NOT NULL,
            action      TEXT        NOT NULL,
            entity_type TEXT,
            entity_id   UUID,
            metadata    JSONB,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    _exec("CREATE INDEX idx_audit_log_entity ON audit_log(entity_type, entity_id)")
    _exec("CREATE INDEX idx_audit_log_actor  ON audit_log(actor)")
    _exec("CREATE INDEX idx_audit_log_ts     ON audit_log(created_at DESC)")

    # seed: тарифные планы
    _exec("""
        INSERT INTO plans (id, code, display_name, duration_days, price_kopecks, is_active, sort_order)
        VALUES
          (gen_random_uuid(), 'm1',  '1 месяц',    30,  20000,  TRUE, 1),
          (gen_random_uuid(), 'm3',  '3 месяца',   90,  45000,  TRUE, 2),
          (gen_random_uuid(), 'm12', '12 месяцев', 365, 150000, TRUE, 3)
    """)


def downgrade() -> None:
    for table in (
        "audit_log", "provisioning_jobs", "subscription_tokens",
        "vpn_clients", "vpn_nodes", "payment_events",
        "payments", "subscriptions", "plans", "users",
    ):
        _exec(f"DROP TABLE IF EXISTS {table} CASCADE")

    for enum in (
        "job_status", "job_operation", "payment_provider",
        "payment_status", "subscription_status",
    ):
        _exec(f"DROP TYPE IF EXISTS {enum}")
