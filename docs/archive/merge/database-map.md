# Карта баз данных BALAGAN и StuffNET

Документ описывает таблицы, которые найдены в audit-документах BALAGAN и StuffNET, и задает безопасный подход к будущему слиянию схем данных.

Текущий статус:

- только документация;
- без переноса пользователей;
- без переноса DB dumps;
- без подключения 3x-ui или Xray;
- без production changes.

## Источники данных

### BALAGAN bot SQLite

Источник: текущий bot state BALAGAN.

Runtime location в старом проекте:

- `/data/bot.db` внутри container;
- host volume `./data:/data`;
- config key `DATABASE_URL`.

### BALAGAN `balagan-sub` SQLite

Источник: текущий customer subscription layer.

Runtime location в старом проекте:

- `/app/data/balagan.db`;
- config key `DB_FILE`.

### 3x-ui DB

Источник: panel state, который определяет реальный access.

Referenced path:

- `/var/lib/docker/volumes/3xui_db/_data/x-ui.db`.

В audit-документах 3x-ui DB используется как read-only источник для сверки `subId`, UUID, expiry, enabled и inbound.

### StuffNET PostgreSQL

Источник: более богатая backend model, которую нельзя автоматически включать в production без отдельной миграции.

## Таблицы BALAGAN

### BALAGAN bot: `users`

Назначение:

- хранит Telegram users, их display data и связь с provisioning/subscription identity.

Ключевые поля:

- `id`;
- `telegram_id`;
- `username`;
- `full_name`;
- `marzban_username`;
- `sub_token`;
- `created_at`.

Связи:

- `payments.user_id` -> `users.id`;
- `sub_token` логически связан с `balagan-sub.users.token`;
- `sub_token` логически связан с 3x-ui `subId`;
- `marzban_username` исторически связан с provisioning label.

Источник истины:

- для Telegram identity: BALAGAN bot DB;
- для active access: не эта таблица одна, а связка bot DB + `balagan-sub` + 3x-ui.

### BALAGAN bot: `payments`

Назначение:

- хранит успешные Telegram Payments и примененные продления.

Ключевые поля:

- `id`;
- `user_id`;
- `tariff_id`;
- `amount_kopecks`;
- `currency`;
- `days`;
- `telegram_charge_id`;
- `provider_charge_id`;
- `created_at`.

Связи:

- `user_id` -> `users.id`;
- `telegram_charge_id` является idempotency key для Telegram payment;
- `tariff_id` связан с тарифами в коде BALAGAN.

Источник истины:

- для исторического факта успешной оплаты: BALAGAN bot DB;
- для текущей даты окончания доступа: 3x-ui expiry, а не payment history.

### BALAGAN `balagan-sub`: `users`

Назначение:

- хранит subscription tokens и default node UUID для customer subscription endpoint `:2097`.

Ключевые поля:

- `token`;
- `name`;
- `uuid`;
- `remark`;
- `enabled`;
- `created_at`;
- `updated_at`.

Связи:

- `token` связан с BALAGAN bot `users.sub_token`;
- `token` связан с `user_nodes.token`;
- `uuid` должен совпадать с panel UUID для default node.

Источник истины:

- для customer subscription URL token и UUID, отдаваемого через `balagan-sub`;
- не является единственным источником истины для expiry.

### BALAGAN `balagan-sub`: `user_nodes`

Назначение:

- хранит per-node UUID и enabled state для multi-node subscriptions.

Ключевые поля:

- `token`;
- `node_id`;
- `uuid`;
- `remark`;
- `enabled`;
- `created_at`;
- `updated_at`.

Связи:

- `token` -> `users.token`;
- `node_id` логически связан с node registry, например `nl` или `de`;
- `uuid` должен соответствовать client UUID на соответствующей 3x-ui node.

Источник истины:

- для состава nodes в customer subscription output;
- требует сверки с 3x-ui перед любой миграцией.

### BALAGAN `balagan-sub`: `audit_log`

Назначение:

- хранит audit операций admin API `balagan-sub`.

Ключевые поля:

- `id`;
- `ts`;
- `op`;
- `token`;
- `changes`;
- `client_ip`.

Связи:

- `token` логически связан с `users.token`.

Источник истины:

- для истории операций `balagan-sub`;
- не является источником истины для active access.

## 3x-ui DB: read-only сущности

Audit-документы не фиксируют полную схему 3x-ui, но validation scripts используют следующие данные:

- client email / Telegram label;
- client UUID;
- `sub_id`;
- `limit_ip`;
- `expiry_time`;
- `enable`;
- inbound id;
- flow/security metadata.

Источник истины:

- для фактического enabled/expiry/inbound/client state;
- для UUID/subId, которые должны совпадать с BALAGAN bot и `balagan-sub`.

Эти данные нельзя автоматически объединять или менять через BALAGAN-STUFF на текущем этапе.

## Таблицы StuffNET

### StuffNET: `users`

Назначение:

- хранит Telegram users, admin status, wallet balance и referral state.

Ключевые поля:

- `id`;
- `telegram_id`;
- `username`;
- `first_name`;
- `last_name`;
- `is_admin`;
- `balance_rub`;
- `referral_code`;
- `referred_by_user_id`;
- `referral_enabled`;
- `last_seen_at`;
- timestamps.

Связи:

- `subscriptions.user_id` -> `users.id`;
- `vpn_clients.user_id` -> `users.id`;
- `balance_transactions.user_id` -> `users.id`;
- `referral_rewards` связаны с referrer/referred user;
- `referred_by_user_id` -> `users.id`.

Источник истины:

- в StuffNET является основной таблицей user profile, wallet и referral identity;
- для BALAGAN migration может быть только target model, не source of truth.

### StuffNET: `plans`

Назначение:

- хранит тарифные планы.

Ключевые поля:

- `id`;
- `code`;
- `title`;
- `price_rub`;
- `duration_days`;
- `protocol`;
- `is_active`;
- timestamps.

Связи:

- `subscriptions.plan_id` -> `plans.id`;
- `payments.plan_id` -> `plans.id`.

Источник истины:

- для StuffNET tariff catalog;
- BALAGAN tariffs сейчас живут в коде, поэтому прямого автоматического merge нет.

### StuffNET: `subscriptions`

Назначение:

- хранит subscription state, tariff snapshots, protocol, expiry и device limits.

Ключевые поля:

- `id`;
- `user_id`;
- `plan_id`;
- `status`;
- `protocol`;
- `tariff_code`;
- `tariff_title_snapshot`;
- `display_name`;
- `price_snapshot_rub`;
- `duration_days_snapshot`;
- `device_limit`;
- `traffic_limit_gb`;
- `source_purchase_type`;
- `default_node_code`;
- `started_at`;
- `expiry_at`;
- reminder timestamps.

Связи:

- `user_id` -> `users.id`;
- `plan_id` -> `plans.id`;
- `subscription_devices.subscription_id` -> `subscriptions.id`;
- `vpn_clients.subscription_id` -> `subscriptions.id`.

Источник истины:

- в StuffNET является источником subscription lifecycle;
- для BALAGAN migration target должен строиться из 3x-ui expiry + `balagan-sub` + payment history, а не автоматически.

### StuffNET: `payments`

Назначение:

- хранит provider payments, top-ups, purchase payments, статус и idempotency.

Ключевые поля:

- `id`;
- `user_id`;
- `plan_id`;
- `payment_type`;
- `provider`;
- `status`;
- `amount`;
- `currency`;
- `provider_payment_id`;
- `idempotence_key`;
- `confirmation_url`;
- `raw_payload_json`;
- `paid_at`;
- timestamps.

Связи:

- `user_id` -> `users.id`;
- `plan_id` -> `plans.id`.

Источник истины:

- для StuffNET billing history;
- для BALAGAN import может принимать historical Telegram payments, но не должен запускать provider calls.

### StuffNET: `webhook_events`

Назначение:

- хранит обработанные provider webhooks и защищает от повторной обработки.

Ключевые поля:

- `id`;
- `source`;
- `external_event_id`;
- `event_type`;
- `payload_json`;
- `payload_hash`;
- `processed`;
- `processed_at`;
- `created_at`.

Связи:

- логически связан с `payments.provider_payment_id` и provider event identifiers.

Источник истины:

- для webhook idempotency и audit обработки provider events.

### StuffNET: `balance_transactions`

Назначение:

- хранит wallet ledger: начисления, списания, manual adjustments, referral rewards.

Ключевые поля:

- `id`;
- `user_id`;
- `operation_type`;
- `amount`;
- `currency`;
- `status`;
- `reference_type`;
- `reference_id`;
- `comment`;
- `created_at`.

Связи:

- `user_id` -> `users.id`;
- `reference_id` может логически ссылаться на payment, subscription или admin action.

Источник истины:

- для wallet balance audit в StuffNET.

### StuffNET: `vpn_nodes`

Назначение:

- хранит VPN node metadata, supported protocols и panel settings.

Ключевые поля:

- `id`;
- `code`;
- `title`;
- `country`;
- `region`;
- `host`;
- `base_url`;
- `verify_tls`;
- `panel_username`;
- `panel_password`;
- `inbound_id`;
- `wireguard_inbound_id`;
- `priority`;
- `capacity`;
- `current_load`;
- `allow_new_users`;
- `is_active`;
- `supported_protocols_json`;
- `last_healthcheck_at`.

Связи:

- `vpn_clients.node_id` -> `vpn_nodes.id`;
- `subscription_devices.node_id` -> `vpn_nodes.id`;
- `panel_accounts.node_id` -> `vpn_nodes.id`.

Источник истины:

- для StuffNET node catalog;
- нельзя принимать как production source без redesign secrets, потому что panel credentials не должны храниться plaintext.

### StuffNET: `vpn_clients`

Назначение:

- хранит VPN client records, external UUID, inbound id, email label и access URL.

Ключевые поля:

- `id`;
- `user_id`;
- `subscription_id`;
- `node_id`;
- `device_name`;
- `device_type`;
- `external_uuid`;
- `inbound_id`;
- `email_label`;
- `access_url`;
- `status`;
- `last_synced_at`;
- timestamps.

Связи:

- `user_id` -> `users.id`;
- `subscription_id` -> `subscriptions.id`;
- `node_id` -> `vpn_nodes.id`;
- может быть связан с `panel_accounts`.

Источник истины:

- для StuffNET provisioning metadata;
- в BALAGAN фактический source of truth для active client остается 3x-ui.

### StuffNET: `subscription_devices`

Назначение:

- хранит устройства внутри subscription и их связь с node.

Ключевые поля:

- `id`;
- `subscription_id`;
- `user_id`;
- `node_id`;
- `name`;
- `status`;
- `external_key`;
- timestamps.

Связи:

- `subscription_id` -> `subscriptions.id`;
- `user_id` -> `users.id`;
- `node_id` -> `vpn_nodes.id`;
- `panel_accounts.subscription_device_id` -> `subscription_devices.id`.

Источник истины:

- для StuffNET device model;
- в BALAGAN нет прямого аналога, поэтому перенос возможен только как новая target abstraction.

### StuffNET: `panel_accounts`

Назначение:

- хранит связь subscription device с panel account и payload/config data.

Ключевые поля:

- `id`;
- `subscription_device_id`;
- `node_id`;
- `panel_name`;
- `panel_client_id`;
- `access_payload`;
- `config_payload`;
- `raw_payload_json`;
- `status`;
- timestamps.

Связи:

- `subscription_device_id` -> `subscription_devices.id`;
- `node_id` -> `vpn_nodes.id`.

Источник истины:

- для StuffNET panel provisioning metadata;
- нельзя автоматически объединять с BALAGAN 3x-ui clients.

### StuffNET: `device_migrations`

Назначение:

- хранит audit переноса devices между nodes.

Ключевые поля:

- `id`;
- `subscription_device_id`;
- `from_node_id`;
- `to_node_id`;
- `status`;
- `reason`;
- timestamps.

Связи:

- `subscription_device_id` -> `subscription_devices.id`;
- `from_node_id`/`to_node_id` -> `vpn_nodes.id`.

Источник истины:

- для истории device migration внутри StuffNET.

### StuffNET: `referral_rewards`

Назначение:

- хранит начисления referral rewards.

Ключевые поля:

- `id`;
- `referrer_user_id`;
- `referred_user_id`;
- `source_transaction_id`;
- `bonus_amount`;
- `bonus_percent`;
- `created_at`.

Связи:

- `referrer_user_id` -> `users.id`;
- `referred_user_id` -> `users.id`;
- `source_transaction_id` -> `balance_transactions.id`.

Источник истины:

- для referral reward audit в StuffNET.

## Таблицы, которые совпадают по смыслу

Полного совпадения схем нет, но есть semantic overlap:

- BALAGAN bot `users` и StuffNET `users`:
  - общий ключ: `telegram_id`;
  - различие: StuffNET добавляет wallet/referral/admin fields.
- BALAGAN bot `payments` и StuffNET `payments`:
  - общий смысл: история оплат;
  - различие: StuffNET отделяет provider payment lifecycle, idempotency и wallet top-ups.
- BALAGAN `balagan-sub users` / `user_nodes` и StuffNET `vpn_clients` / `panel_accounts` / `subscription_devices`:
  - общий смысл: связь user/subscription с VPN access;
  - различие: BALAGAN хранит token/UUID для customer subscription output, StuffNET хранит более широкую provisioning model.
- BALAGAN `audit_log` и StuffNET `webhook_events` / будущий `services/analytics`:
  - общий смысл: audit trail;
  - различие: разные domains и разные event sources.

## Таблицы, отсутствующие в BALAGAN

В BALAGAN нет прямого аналога:

- `plans`;
- `subscriptions`;
- `webhook_events`;
- `balance_transactions`;
- `vpn_nodes`;
- `vpn_clients` как отдельной durable target model;
- `subscription_devices`;
- `panel_accounts`;
- `device_migrations`;
- `referral_rewards`.

## Таблицы, отсутствующие в StuffNET

В StuffNET нет прямого аналога:

- `balagan-sub.users` как customer subscription token source для `:2097`;
- `balagan-sub.user_nodes` как exact output registry для BALAGAN subscription links;
- `balagan-sub.audit_log` именно как audit log текущего subscription microservice;
- BALAGAN bot `users.sub_token` как primary bridge к current production subscription URL.

## Таблицы, которые нужно объединить

Объединять нужно только через explicit mapping и dry-run:

- BALAGAN bot `users` -> target `users`;
- BALAGAN bot `payments` -> target `payments` и, возможно, `balance_transactions`;
- BALAGAN bot `users.sub_token` + `balagan-sub.users` + `balagan-sub.user_nodes` + 3x-ui state -> target `subscriptions`, `subscription_devices`, `panel_accounts` или `vpn_clients`;
- `balagan-sub.audit_log` -> future `services/analytics` event model, если будет принято такое решение.

## Таблицы, которые нельзя объединять автоматически

Нельзя автоматически объединять:

- BALAGAN bot `payments` и StuffNET `payments`, потому что payment lifecycle и idempotency model разные;
- `balagan-sub.users` и StuffNET `users`, потому что первое — subscription token registry, а второе — user profile;
- `balagan-sub.user_nodes` и StuffNET `vpn_nodes`, потому что `user_nodes` хранит per-user node UUID, а `vpn_nodes` хранит node catalog;
- `balagan-sub.user_nodes` и StuffNET `panel_accounts`, потому что panel account metadata и customer subscription output не эквивалентны;
- StuffNET `vpn_nodes`, если в них есть panel credentials;
- 3x-ui panel DB и любые target tables, если нет read-only reconciliation и rollback point;
- любые таблицы с active subscriptions, если перенос может менять expiry, enabled, UUID, `subId` или customer token.

## Безопасный план миграции схемы данных

### Этап 1: Зафиксировать текущие схемы

- Сохранить этот database map.
- Для BALAGAN bot DB, `balagan-sub` DB и 3x-ui DB подготовить read-only schema export из backup.
- Для StuffNET подготовить schema snapshot из migrations/models.
- Не коммитить DB files или dumps.

### Этап 2: Создать mapping specification

- Описать mapping по каждому target field.
- Отдельно указать required fields, nullable fields и derived fields.
- Для каждого field указать source of truth.
- Для каждого conflict rule указать deterministic resolution.

### Этап 3: Dry-run import на synthetic fixtures

- Создать synthetic users, payments, subscriptions и node records.
- Проверить, что import не требует real secrets.
- Проверить idempotency повторного import.
- Проверить duplicate detection.

### Этап 4: Dry-run import на production snapshots

- Использовать только approved backups.
- Хранить snapshots вне Git.
- Не подключать live providers, 3x-ui или Xray.
- Не выполнять write calls.
- Сформировать reconciliation report.

### Этап 5: Проверить access parity

- Для sample users сравнить:
  - BALAGAN bot `sub_token`;
  - `balagan-sub` token/UUID/node rows;
  - 3x-ui `subId`, UUID, expiry, enabled;
  - target subscription/device/panel metadata.
- Подтвердить, что generated subscription output не меняется.

### Этап 6: Подготовить rollback plan

- Перед любым schema cutover подготовить backups.
- Описать rollback для target DB.
- Описать rollback для bot и `balagan-sub`.
- Отдельно запретить любые panel writes без rollback point.

### Этап 7: Отдельное решение о production migration

- Production migration не входит в этот документ.
- Перед ней нужны approval, maintenance window, backups, dry-run reports, pilot и rollback owner.
- До отдельного решения source of truth для active access остается в старом BALAGAN + `balagan-sub` + 3x-ui.

