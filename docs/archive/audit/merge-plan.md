# План слияния BALAGAN-STUFF

Дата: 2026-06-17

Документ является планом. Он не разрешает deploy, production edits, изменения Xray/3x-ui, changes users/subscriptions/ports, data migration или Git history rewrite.

## Текущая целевая структура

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
├── docs/
│   ├── audit/
│   ├── architecture/
│   ├── merge/
│   └── legal/
├── scripts/
│   ├── backup/
│   ├── migration/
│   └── maintenance/
├── .env.example
├── .gitignore
└── README.md
```

## Что переносить из BALAGAN

- `bot/`: customer UX, copy, admin commands, production-specific subscription flow, diagnostics.
- `bot/services/node_client.py`, `multi_node.py`, `xui.py`: поведение после оборачивания в безопасный provisioning interface.
- `balagan-sub/`: compatibility subscription service до тех пор, пока новый `services/subscriptions` не воспроизведет `:2097` behavior.
- `scripts/validate_sub.py`: в `scripts/maintenance/validate_sub.py`.
- `scripts/backfill_de.py`: в `scripts/migration/backfill_de.py`, только dry-run by default и с safety gates.
- `server/cloudflare_ws_tls/site/`: в `apps/web/`.
- `server/cloudflare_ws_tls/site/oferta` и `privacy`: в `docs/legal/` или web content.
- Existing docs: в `docs/architecture`, `docs/audit`, `docs/merge`, operational docs.
- `.env.example` knowledge без real `.env` values.

## Что переносить из StuffNET

- Идеи billing service: payments, balance ledger, webhook events, reconciliation.
- SQLAlchemy model/repository/service layering как pattern.
- Subscription service concepts: plans, subscription snapshots, expiry/reminder fields.
- Provisioning concepts: nodes, devices, panel accounts, migrations.
- Admin API structure и admin snapshots.
- Тесты для payments, webhook idempotency, subscriptions, security/resilience, device access.
- Tariff catalog approach после mapping BALAGAN tariffs.

## Что переписать

- Unified `provisioning` service API:
  - должен сохранять BALAGAN `sub_token` и `balagan-sub :2097` customer URL behavior;
  - должен иметь dry-run/read-only reconciliation modes;
  - не должен default to 3x-ui `:2096` customer links.
- Единая интеграция bot service:
  - сохранить BALAGAN customer copy там, где она production-specific;
  - использовать service/repository layer только после адаптации.
- Модель платежей:
  - импортировать Telegram Payments history как historical ledger;
  - сохранить idempotency по `telegram_charge_id`;
  - добавить provider idempotency/webhook events.
- Модель nodes и credentials:
  - не хранить plaintext panel credentials в app DB;
  - ссылаться на secrets через отдельный deployment secrets layer.
- Слой совместимости subscriptions:
  - сначала только fixtures/read-only parity;
  - production cutover возможен только после доказанной совместимости.

## Что удалить или архивировать позже

Удалять только после migration и rollback window:

- duplicate bot handlers, которые заменены final bot;
- Marzban reserve code, если он официально decommissioned;
- mock payment endpoints из production builds;
- generated caches (`__pycache__`, `.pytest_cache`, local `.venv`);
- historical setup scripts, замененные tested automation.

На текущем этапе ничего из старых репозиториев не удалять.

## Безопасный порядок слияния

1. Заморозка production changes:
   - no panel edits;
   - no Xray edits;
   - no port changes;
   - no subscription source changes;
   - no mass DE backfill.
2. Бэкапы:
   - bot SQLite;
   - `balagan-sub` SQLite;
   - 3x-ui DB;
   - Xray/3x-ui config;
   - production `.env`;
   - web/legal content;
   - container image/deploy artifact references.
3. Documentation-only monorepo:
   - структура;
   - audit/merge docs;
   - no runtime until отдельного решения.
4. Безопасные concepts:
   - billing/referral/admin/analytics concepts;
   - synthetic fixtures only;
   - no production writes.
5. Read-only reconciliation:
   - bot DB vs `balagan-sub` DB vs 3x-ui DB vs future target model;
   - reports only.
6. BALAGAN-compatible subscriptions:
   - сохранить `:2097`;
   - проверить generated subscription profiles на fixtures.
7. Bot/web migration:
   - сохранить BALAGAN user-facing flow;
   - сравнить behavior на snapshots.
8. Staging dry-runs:
   - import users/payments/subscriptions только на snapshots;
   - no production panel write endpoints.
9. Pilot:
   - test users only;
   - explicit rollback point.
10. Production cutover:
   - только после backups, dry-runs, tests, pilot и approval.

## Проверки перед переносом

- Убедиться, что не копируются real `.env`, DB, dumps, private keys, provider tokens.
- Убедиться, что secrets не попадают в Git.
- Проверить idempotency для Telegram charge IDs и provider webhook IDs.
- Проверить, что active BALAGAN `sub_token` имеет:
  - bot user row;
  - `balagan-sub` user row;
  - matching 3x-ui `subId`;
  - valid UUID в subscription output;
  - correct enabled/expiry state.
- Проверить, что `:2097` output работает в Anywhere Proxy и Hiddify.
- Проверить, что customer не получает 3x-ui `:2096` links.
- Проверить admin permission model.

## Предлагаемая карта компонентов

- `apps/bot`: BALAGAN bot UI + selected StuffNET richer flows после UX review.
- `apps/web`: BALAGAN static site/legal pages.
- `apps/admin`: StuffNET admin concepts и будущий admin UI/API.
- `services/billing`: StuffNET payment/balance/webhook/reconciliation ideas.
- `services/subscriptions`: BALAGAN `balagan-sub` compatibility + StuffNET subscription model.
- `services/provisioning`: BALAGAN 3x-ui adapters + StuffNET node/device abstractions.
- `services/analytics`: audit logs, subscription health, revenue/ops metrics.
- `scripts/backup`: backup scripts.
- `scripts/migration`: import/reconcile/backfill scripts.
- `scripts/maintenance`: validators и diagnostics.

## Критические ограничения

- Не переписывать Git history.
- Не делать deploy из нового repo.
- Не заменять `balagan-sub` в production до parity proof.
- Не менять Xray, 3x-ui, users, subscriptions, ports, production configs или active inbounds.
- Не rotating UUIDs, subIds, panel credentials или Reality params во время merge planning.

