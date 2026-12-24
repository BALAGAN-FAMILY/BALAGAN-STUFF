# Базы данных BALAGAN

PostgreSQL 16 обслуживает две независимые БД со схемой `public`. В каждой есть служебная таблица Alembic `alembic_version(version_num)`. Ниже указаны последние ревизии в Git. Версию конкретного экземпляра проверяют отдельно в каждой БД. [Роли и миграции](database-role-isolation.md).

| Владелец данных | БД | Прикладных таблиц | Ревизия | Источники |
|---|---|---:|---|---|
| Core | `balagan` | 18 | `0019` | [Модели](../core/control-plane/src/control_plane/models.py), [миграции](../core/control-plane/migrations/versions/) |
| Billing | `balagan_billing` | 10 | `billing_0015` | [Модели](../core/billing/src/billing/models.py), [миграции](../core/billing/migrations/versions/) |

Core управляет доступом, назначениями и доставкой команд через транзакционный outbox и WSS, который открывает Node Agent. Billing ведёт заказы, платежи и выдачу подписок через API Core. `subscriptions.core_subscription_id` в Billing логически указывает на `subscriptions.id` в Core. Межбазового внешнего ключа нет. Для сверки важны оба идентификатора подписки, поскольку у одной учётной записи бывает несколько подписок. Историческая схема из `backend/` относится к прежнему стеку.

## Как читать справочник

Указаны столбцы моделей PostgreSQL. `?` допускает NULL, `U` означает уникальность одного столбца, `PK` — первичный ключ, стрелка ведёт к внешнему ключу внутри той же БД. Таблицы с `TimestampMixin` или `Timestamps` дополнительно содержат `created_at` и `updated_at` типа `timestamptz`. Исключения — `plans`, `audit_log` и `node_rotation_events`, для них перечислены все поля. Строковые статусы ниже отражают значения приложения. Ограничения CHECK отмечены отдельно.

## Core — учётные записи и доступ

В `0001–0006` появились базовая схема, сроки, идемпотентность, уровни доступа, счётчики и 64-битные идентификаторы. В `0007` снята уникальность Telegram ID. В `0008` прежние `users` стали `subscriptions`, прежние `subscriptions` стали `subscription_tokens`, а новые `users` объединили учётные записи. Дочерние таблицы перешли на `subscription_id`. В `0012` добавлен зашифрованный токен для реплик, в `0014–0015` — семейные подписки и их владельцы.

### users

`id bigint PK`, `telegram_id? bigint U`.

### subscriptions

`id bigint PK`, `user_id bigint → users.id`, `status varchar(16)`, `generation int`, `access_tier varchar(16)`, `kind varchar(16)`, `family_label? varchar(80)`, `family_owner_telegram_id? bigint`, `expires_at? timestamptz`, `suspended_at? timestamptz`, `deletion_due_at? timestamptz`, `deleted_at? timestamptz`.

### subscription_tokens

`id bigint PK`, `subscription_id bigint U → subscriptions.id`, `token_hash varchar(64) U`, `encrypted_token? text`, `status varchar(16)`, `revoked_at? timestamptz`.

### idempotency_records

`key varchar(128) PK`, `operation varchar(64)`, `subscription_id bigint → subscriptions.id`, `encrypted_token text`.

У одной записи `users` может быть несколько `subscriptions`. Жизненный цикл подписки — `active`, `suspended`, `deleting`, `deleted`. Срок и отложенное удаление задают `expires_at` и `deletion_due_at`. Уровни доступа — `standard` и `regions`. У токена свои состояния `active`, `suspended`, `revoked`. Повтор операции связывают с подпиской по ключу идемпотентности.

CHECK требует для `regular` пустой метки, для `family` — заданной метки, `regions` и NULL в `expires_at`. Владелец может быть NULL. Заданный владелец должен быть положительным и допустим только для `family`. Частичный уникальный индекс ограничивает пару владельца и метки у активных семейных подписок с заполненным владельцем. При наличии семейных строк до `0015` миграция требует параметр `family_legacy_owner_telegram_id`.

## Core — ноды и конфигурации

### nodes

`id bigint PK`, `name varchar(63) U`, `pool? varchar(63)`, `rotation_id? uuid U`, `status varchar(16)`, `desired_revision int`, `applied_revision int`, `last_seen? timestamptz`, `connected bool`, `capability_hash? varchar(71)`, `capabilities json`, `versions json`.

### node_credentials

`id bigint PK`, `node_id bigint → nodes.id`, `fingerprint varchar(71) U`, `serial varchar(64) U`, `not_before timestamptz`, `not_after timestamptz`, `revoked_at? timestamptz`.

### enrollment_tokens

`id bigint PK`, `token_hash varchar(64) U`, `requested_name varchar(63)`, `pool? varchar(63)`, `rotation_id? uuid U`, `expires_at timestamptz`, `consumed_at? timestamptz`, `request_nonce? varchar(128)`, `csr_hash? varchar(64)`, `response? json`.

### inbound_instances

`id bigint PK`, `node_id bigint → nodes.id`, `name varchar(256)`, `status bool`, `order_id int`, `instance_id varchar(128)`, `inbound_type varchar(128)`, `profile varchar(128)`, `adapter varchar(128)`, `runtime_status varchar(16)`, `operations json`, `manifest json`.

### user_assignments

`id bigint PK`, `subscription_id bigint → subscriptions.id`, `subscription_generation int`, `inbound_instance_id bigint → inbound_instances.id`, `desired_status varchar(16)`, `actual_status varchar(16)`, `desired_revision int`, `last_error? json`, `last_attempt_at? timestamptz`.

### client_configs

`id bigint PK`, `assignment_id bigint → user_assignments.id`, `config_type varchar(64)`, `media_type varchar(128)`, `content text`, `content_hash varchar(71)`, `produced_revision int`, `published bool`.

`nodes.status` задаёт административное состояние (`active` допускает управление), а `connected` и `last_seen` отражают связь. В `0019` добавлены уникальные индексы по `rotation_id` на нодах и токенах регистрации. Это временная идентичность тестовой ноды, свойство `role` вычисляется в модели.

В `0009` прежний статус инстанса стал `runtime_status` (например, `ready`, `degraded`, `offline`). Отдельный флаг публикации `status` с `0010` логический, с `0011` порядок задаёт `order_id`. Уникальны пары `(node_id, instance_id)` и `(assignment_id, content_hash)`, а также тройка `(subscription_id, subscription_generation, inbound_instance_id)`. Назначение хранит цель `active`, `suspended` или `deleted` и фактическое состояние, которое также бывает `pending`, `retrying` или `failed`.

## Core — доставка и обновление подписок

### commands

`id bigint PK`, `node_id bigint → nodes.id`, `subscription_id? bigint → subscriptions.id`, `subscription_generation? int`, `command_type varchar(64)`, `desired_revision int`, `payload json`, `status varchar(16)`, `attempt_count int`, `available_at timestamptz`, `deadline timestamptz`, `result? json`.

### command_outbox

`id bigint PK`, `command_id bigint U → commands.id`, `status varchar(16)`, `attempt_count int`, `available_at timestamptz`, `delivered_at? timestamptz`.

### refresh_jobs

`id bigint PK`, `scope varchar(16)`, `actor_telegram_id bigint`, `status varchar(16)`, `active_slot? bool U`, `target_subscription_ids json`, `command_ids json`, `replica_confirmed_ids json`, `skipped_subscription_ids json`, `replica_cursor int`, `next_index int`, `skipped int`, `node_succeeded int`, `failure_reason? varchar(128)`, `completed_at? timestamptz`.

Команда проходит через `queued`, `delivered`, `accepted`, возможен `retrying`. Конечные состояния — `succeeded`, `failed`, `expired`. В outbox свои состояния `pending`, `delivered`, `completed`. Доставка ещё не подтверждает применение. Повторы используют индекс `commands(status, available_at)`, поиск реплик с `0013` — `(node_id, subscription_id, command_type, id)`, выдача outbox с `0017` — `(status, available_at, command_id)`.

Задание обновления из `0016` занимает уникальный активный слот. Состояния — `queued`, `running`, `waiting_nodes`, `waiting_replica`, `complete`, `failed`. Списки целей и подтверждений вместе с курсорами сохраняют прогресс между попытками.

## Core — ротация нод

### node_rotations

`id uuid PK`, `target_node_id bigint → nodes.id`, `source_name varchar(63)`, `stage varchar(32)`, `active_slot? varchar(63) U`, `actor_admin_id bigint`, `approved_by? bigint`, `rejected_by? bigint`, `cancelled_by? bigint`, `candidate_id? varchar(128)`, `candidate_ip? varchar(45)`, `test_hostname? varchar(253)`, `test_subscription_url? text`, `old_server_id? varchar(128)`, `old_server_ip? varchar(45)`, `old_provider? varchar(63)`, `old_retirement_mode varchar(16)`, `selected_network? varchar(63)`, `attempted_networks json`, `switched_at? timestamptz`, `retirement_at? timestamptz`, `cleanup_completed_at? timestamptz`, `test_cleanup_completed_at? timestamptz`, `old_retired_at? timestamptz`, `rollback_completed_at? timestamptz`, `failed_stage? varchar(32)`, `failure_code? varchar(64)`, `attempt_count int`, `next_attempt_at? timestamptz`, `version int`, `runtime_state json`, `commands_fenced bool`, `dispatch_fenced bool`, `migration_applied_at? timestamptz`, `migration_started_at? timestamptz`, `retry_of_id? uuid U → node_rotations.id`, `completed_at? timestamptz`.

### node_rotation_events

`id uuid PK`, `operation_id uuid → node_rotations.id`, `sequence int`, `event_type varchar(32)`, `stage varchar(32)`, `notification_pending bool`, `delivered_admin_ids json`, `notification_attempts int`, `notification_available_at timestamptz`, `created_at timestamptz`.

Ревизия `0018` ограничивает `stage` через CHECK. Этапы основной операции — `confirmation`, `queued`, `provisioning`, `awaiting_test`, `migrating`, `switched`, `waiting_retirement`, `complete`. Также допустимы `cleanup`, `rejected`, `cancelled`, `failed`, `rolling_back`. Только `complete`, `rejected` и `cancelled` освобождают слот. На остальных этапах `active_slot = source_name`, включая `failed`.

Режим вывода старой ноды — `manual` или `managed`. Версия начинается с единицы, число попыток неотрицательно. Для тестовой ссылки проверяется префикс шифрованного значения. Уникальна пара `(operation_id, sequence)`. Доставку событий администраторам отслеживают отдельно от этапа операции.

## Core — отчёты и аудит

### node_reports

`id bigint PK`, `node_id bigint → nodes.id`, `report_type varchar(32)`, `sequence int`, `report_hash? varchar(71)`, `payload json`, `observed_at timestamptz`.

### traffic_counters

`id bigint PK`, `subscription_id bigint → subscriptions.id`, `inbound_instance_id bigint → inbound_instances.id`, `last_upload_bytes bigint`, `last_download_bytes bigint`, `upload_bytes bigint`, `download_bytes bigint`.

### audit_log

`id bigint PK`, `actor varchar(128)`, `operation varchar(128)`, `target_type varchar(64)`, `target_id varchar(128)`, `before? json`, `after? json`, `created_at timestamptz`.

Для каждого типа отчёта хранится одна запись на ноду, для каждой пары подписки и инстанса — один счётчик. Последние показания отделены от накопленного трафика в байтах. При удалении родителя внешние ключи Core ссылающихся таблиц используют CASCADE, кроме ссылок ротации на целевую ноду и предыдущую операцию, где действует NO ACTION.

## Billing — каталог, клиенты и подписки

`billing_0001–0004` ввели базовые таблицы, расширили идентификаторы Telegram и добавили администрирование и уровни доступа. `billing_0005–0006` оставили учёт рефералов без таблицы партнёрских начислений. `billing_0007–0010` обновили идентификаторы подписок, флаг администратора и связь с Core. В `billing_0015` изменены сохранённые ссылки со старым префиксом на адрес CDN.

### plans

`id bigint PK`, `code varchar(16) U`, `display_name varchar(64)`, `access_tier varchar(16)`, `duration_days int`, `price_rubles int`, `sort_order int`, `active bool`.

### customers

`id bigint PK`, `telegram_id bigint U`, `username? varchar(64)`, `full_name? varchar(256)`, `is_admin bool`, `partner_id? bigint → partners.id`, `first_started_at? timestamptz`, `referred_at? timestamptz`, `selected_discount_promo_id? bigint → discount_promos.id`.

### partners

`id bigint PK`, `telegram_id? bigint U`, `name varchar(128)`, `ref_code varchar(64) U`, `promo_code? varchar(64) U`, `is_active bool`.

### subscriptions

`id bigint PK`, `core_subscription_id? bigint`, `telegram_id bigint`, `status varchar(16)`, `plan_code varchar(16) → plans.code`, `subscription_url? text`, `issued_at? timestamptz`, `expires_at? timestamptz`, `issued_by varchar(16)`.

Состояния подписки Billing — `pending`, `active`, `suspended`, `expired`, `deleted`. Истечение также вычисляется по сроку. При удалении тарифа или партнёра действует RESTRICT для связанных подписок или клиентов соответственно. `core_subscription_id` допускает NULL, после `billing_0010` прежняя уникальность `core_user_id` снята.

## Billing — платежи и выдача

### orders

`id bigint PK`, `customer_id bigint → customers.id`, `subscription_id? bigint → subscriptions.id`, `idempotency_key varchar(128)`, `operation varchar(16)`, `plan_code varchar(16)`, `access_tier varchar(16)`, `duration_days int`, `amount_rubles int`, `base_amount_rubles int`, `discount_amount_rubles int`, `discount_promo_id? bigint → discount_promos.id`, `currency varchar(3)`, `provider varchar(32)`, `provider_payment_id? varchar(128) U`, `status varchar(24)`, `target_expires_at? timestamptz`, `last_error? text`.

### payment_events

`id bigint PK`, `order_id bigint → orders.id`, `provider varchar(32)`, `provider_event_id varchar(128)`, `event_type varchar(64)`.

### provision_jobs

`order_id bigint PK → orders.id`, `status varchar(24)`, `attempt_count int`, `available_at timestamptz`, `last_error? text`.

### notifications

`id bigint PK`, `subscription_id? bigint → subscriptions.id`, `telegram_id bigint`, `kind varchar(32)`, `payload text`, `status varchar(16)`, `available_at timestamptz`.

В `billing_0014` добавлены `issue` и `renew`, обновлены тарифы и введены шестимесячные планы. Суммы указаны в целых рублях. Заказ сохраняет условия покупки. Уникальны `(customer_id, idempotency_key)` и `(provider, provider_event_id)`.

- Заказ — `pending`, `paid`, `provisioning`, `retry_wait`, `active` или `canceled`.
- Задание выдачи — `pending`, `provisioning`, `retry_wait`, `done` или `failed`. На заказ приходится максимум одно задание.
- Уведомление — `pending` или `sent`. В `billing_0011` добавлены напоминания, уникальность `(subscription_id, kind)` и индекс доставки `(status, available_at)`. При NULL в ссылке на подписку PostgreSQL допускает повторы.

Удаление клиента каскадно удаляет заказы, удаление заказа — события оплаты и задание. Удаление подписки обнуляет ссылки в заказах и уведомлениях.

## Billing — скидки

### discount_promos

`id bigint PK`, `code varchar(32) U`, `discount_percent int`, `duration_hours int`, `valid_until? timestamptz`, `max_redemptions int`, `redemption_count int`, `is_active bool`, `created_by_telegram_id bigint`.

### promo_redemptions

`id bigint PK`, `promo_id bigint → discount_promos.id`, `customer_id bigint → customers.id`, `order_id bigint U → orders.id`, `status varchar(16)`.

`billing_0012–0013` добавили скидки и бессрочные промокоды. Резерв `reserved` переходит в `consumed` или `released`. На заказ допускается одно применение. Для проверки лимитов есть индекс `(promo_id, customer_id, status)`. Удаление клиента или заказа каскадно удаляет применения, ссылка применения блокирует удаление промокода. Удаление промокода обнуляет ссылки в клиентах и заказах.

## Локальные базы SQLite

Сервисы создают эти таблицы при запуске собственным кодом. Версии Alembic Core и Billing к ним не относятся. Боты обращаются к прикладным API. Финансовая выгрузка дополнительно читает Billing с ограниченными правами.

| Сервис и файл | Таблица и первичный ключ | Остальные поля |
|---|---|---|
| [Telegram Bot](../core/telegram-bot/src/balagan_bot/dashboard.py), `ui-state.sqlite3` | `message_pairs(chat_id)` | `user_id`, `welcome_message_id`, `current_message_id`, `updated_at` |
| [Family Bot](../core/family-bot/src/family_bot/chat_ui.py), `ui.sqlite3` | `screens(chat_id)` | `message_id` |
| Family Bot | `rotation_notifications(chat_id)` | `operation_id`, `status`, `test_ready` |
| [Finance Exporter](../core/finance-exporter/src/finance_exporter/runtime.py), `cache.sqlite3` | `cache(key)` | `value`, `at` для проверки срока кэша |
| Finance Exporter | `state(key)` | `value` |
| [Node Agent](../nodes/node-agent/src/node_agent/journal.py), `journal.sqlite3` | `commands(command_id)` | `payload_hash`, `payload_json`, `command_type`, `user_id`, `user_generation`, `desired_revision`, `status`, `result_json`, `created_at`, `updated_at` |
| Node Agent | `user_generations(user_id)` | `highest_generation`, `deleted`, `client_uuid` |
| Node Agent | `metadata(key)` | `value` |
| Node Agent | `target_revision_fences(user_id, instance_id)` | `generation`, `revision` |
| Node Agent | `outbound_messages(message_id)` | `body_json`, `created_at`, `sent_at`, `last_attempt_at` |
| Node Agent | `subscription_replicas(token_hash)` | `content`, `headers_json`, `digest`, `version`, `deleted`, `updated_at` |

Журнал агента использует WAL и `synchronous=FULL` при записи. Хеш нагрузки позволяет обнаружить повтор с изменённым содержимым. Статусы исполнения — `accepted`, `running`, `succeeded`, `retrying`, `failed`, `expired`. Поколения и ревизии защищают локальное состояние от устаревших команд. Индекс очереди исходящих сообщений охватывает `sent_at, last_attempt_at, created_at`. При обновлении старого журнала агент добавляет недостающие `last_attempt_at` и `client_uuid`, заполняет отсутствующие идентификаторы и переносит записи из прежнего `subscription_cache` в реплики с хешем токена и начальной версией 0.

Файлы SQLite, резервные копии и содержимое конфигураций требуют закрытого доступа. Для ревью схемы достаточно имён столбцов и ограничений.
