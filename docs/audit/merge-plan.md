# Merge Plan: BALAGAN Platform Monorepo

Date: 2026-06-17

This is a planning document only. It does not authorize deployment, production edits, Xray/3x-ui edits, user edits, subscription edits, port edits, data migration, or Git history rewrite.

## Target Monorepo Layout

```text
balagan-platform/
├── apps/
│   ├── bot/
│   ├── web/
│   └── admin/
├── services/
│   ├── billing/
│   ├── subscriptions/
│   ├── provisioning/
│   └── analytics/
├── packages/
│   ├── shared/
│   └── config/
├── infra/
│   ├── docker/
│   ├── nginx/
│   ├── deploy/
│   └── monitoring/
├── docs/
│   ├── audit/
│   ├── architecture/
│   ├── api/
│   └── legal/
├── scripts/
│   ├── backup/
│   ├── migration/
│   └── maintenance/
├── .env.example
├── docker-compose.yml
├── README.md
└── CHANGELOG.md
```

## What to Move from BALAGAN

- `bot/` customer UX, copy, admin commands, production-specific subscription flow, diagnostics.
- `bot/services/node_client.py`, `multi_node.py`, and `xui.py` behavior after wrapping behind a new provisioning interface.
- `balagan-sub/` as the compatibility subscription service until the new subscriptions service fully reproduces `:2097` behavior.
- `scripts/validate_sub.py` into `scripts/maintenance/validate_sub.py`.
- `scripts/backfill_de.py` into `scripts/migration/backfill_de.py`, kept dry-run by default and gated.
- `server/cloudflare_ws_tls/site/` into `apps/web/`.
- `server/cloudflare_ws_tls/site/oferta` and `privacy` into `docs/legal/` or web route content.
- Existing docs into `docs/architecture`, `docs/audit`, and `docs/operations` as appropriate.
- Production `.env.example` knowledge, but not real `.env` values.

## What to Move from StuffNET

- FastAPI app skeleton into backend services.
- SQLAlchemy models/repositories/service layering, adapted to BALAGAN naming.
- Alembic migration structure.
- Billing service: payments, balance ledger, webhook events, reconciliation.
- Subscription service: plans, subscription snapshots, expiry/reminder fields.
- Provisioning service concepts: nodes, devices, panel accounts, migrations.
- Admin API structure.
- Tests for payments, webhook idempotency, subscriptions, security/resilience, device access.
- Tariff catalog approach from `config/tariffs.json`, after mapping BALAGAN tariffs.

## What to Rewrite

- Unified `provisioning` service API:
  - must preserve BALAGAN `sub_token` and `balagan-sub :2097` customer URL behavior;
  - must expose dry-run and read-only reconciliation modes;
  - must not default to 3x-ui `:2096` customer links.
- Unified bot service injection:
  - keep BALAGAN customer copy where production-specific;
  - use StuffNET service/repository layer under the handlers.
- Payment model:
  - map Telegram Payments history from BALAGAN into a richer ledger;
  - keep idempotency by `telegram_charge_id` and introduce provider idempotency/webhook events.
- Node and credential model:
  - remove plaintext panel credentials from persistent app DB;
  - reference secrets through env or a secret manager.
- Subscription compatibility layer:
  - initial phase should write to new DB and old balagan-sub only in controlled dual-write tests;
  - production cutover requires proof that old and new subscription output match.
- Docker/infra:
  - design staging compose first;
  - production host networking/ports must be documented and not inherited blindly.

## What to Delete or Archive Later

Delete only after migration and rollback window are complete:

- Duplicate bot handlers superseded by the final bot.
- Marzban reserve code if the business explicitly decommissions Marzban.
- StuffNET mock payment endpoints from production builds.
- Old generated caches: `__pycache__`, `.pytest_cache`, local `.venv` if present in working tree.
- Historical setup scripts that are replaced by tested infra automation.

Do not delete in the audit phase.

## Safe Merge Order

1. Freeze production changes:
   - no panel edits;
   - no Xray edits;
   - no port changes;
   - no subscription source changes;
   - no mass DE backfill.
2. Take backups:
   - bot SQLite;
   - balagan-sub SQLite;
   - 3x-ui DB;
   - Xray/3x-ui config;
   - production `.env` files;
   - website/legal content;
   - current container images or deploy artifact references.
3. Build a staging monorepo:
   - create target directory structure;
   - copy source code without real secrets or production DB files;
   - keep production URLs disabled by default.
4. Add shared config package:
   - typed env settings;
   - explicit production/staging separation;
   - `.env.example` only.
5. Port backend foundation from StuffNET:
   - FastAPI app;
   - PostgreSQL;
   - Alembic;
   - repository/service pattern;
   - no production panel writes.
6. Port BALAGAN subscription compatibility:
   - implement `balagan-sub` behavior as `services/subscriptions` or keep it as a compatibility service;
   - tests must compare generated subscription profiles with known safe fixtures.
7. Port billing:
   - start with historical import mode;
   - keep live provider webhooks disabled in staging until endpoint signing/idempotency is tested.
8. Port bot:
   - keep BALAGAN user-facing flow;
   - connect to new backend in staging;
   - compare bot responses for existing user snapshots.
9. Add read-only reconciliation:
   - bot DB vs balagan-sub DB vs 3x-ui DB vs new DB;
   - report missing, duplicate, expired, and mismatched users.
10. Run staging dry-runs:
    - import users;
    - import payments;
    - import subscriptions;
    - generate subscription URLs;
    - do not call production panel write endpoints.
11. Controlled pilot:
    - one or a few test users only;
    - explicit rollback point;
    - validate client app refresh and expiry extension.
12. Production cutover:
    - only after backups, dry-run reports, staging tests, and pilot pass.

## Required Checks Before Any Transfer

- Confirm no real `.env`, DB, dumps, private keys, or provider tokens are copied.
- Confirm all secret-bearing settings are supplied from deployment secrets, not Git.
- Run Alembic migrations on an empty staging DB.
- Run full unit test suite for both imported code paths.
- Run read-only reconciliation against production snapshots.
- Verify every active BALAGAN `sub_token` has:
  - bot user row;
  - balagan-sub user row;
  - matching 3x-ui `subId`;
  - valid UUID in generated subscription output;
  - correct enabled/expiry state.
- Verify `:2097` subscription output remains accepted by Anywhere Proxy and Hiddify.
- Verify no code path sends customers 3x-ui `:2096` links.
- Verify payment idempotency for Telegram charge IDs and new provider webhook IDs.
- Verify admin commands cannot grant/revoke users without admin identity.
- Verify port bindings in staging do not collide with production.

## Proposed Component Mapping

- `apps/bot`: BALAGAN bot UI + selected StuffNET richer flows after UX review.
- `apps/web`: BALAGAN static site/legal pages, later migrated to preferred web stack.
- `apps/admin`: StuffNET admin HTTP endpoints and future admin UI.
- `services/billing`: StuffNET payment/balance/webhook/reconciliation code.
- `services/subscriptions`: BALAGAN `balagan-sub` compatibility plus StuffNET subscription model.
- `services/provisioning`: BALAGAN 3x-ui adapters plus StuffNET node/device abstractions.
- `services/analytics`: later service for audit logs, subscription health, revenue metrics.
- `packages/shared`: common schemas, enums, date/time helpers, money types.
- `packages/config`: typed settings and env parsing.
- `infra/docker`: compose files and Dockerfiles.
- `infra/nginx` or `infra/caddy`: reverse proxy configs. Name can be `nginx` per requested target structure even if Caddy configs are archived.
- `infra/deploy`: deployment scripts after staging is defined.
- `infra/monitoring`: Netdata/healthcheck docs and configs.
- `scripts/backup`: DB and config backup scripts.
- `scripts/migration`: import/reconcile/backfill scripts.
- `scripts/maintenance`: validators and diagnostics.

## Critical Non-Goals for the Merge Phase

- Do not rewrite Git history.
- Do not deploy from the new monorepo.
- Do not replace balagan-sub in production until parity is proven.
- Do not change Xray, 3x-ui, users, subscriptions, ports, production configs, or active inbounds.
- Do not rotate UUIDs, subIds, panel credentials, or Reality parameters during merge.

