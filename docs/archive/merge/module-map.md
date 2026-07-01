# Карта переноса модулей

Документ описывает, какие части BALAGAN и StuffNET могут попасть в будущий BALAGAN-STUFF и в какие каталоги нового репозитория.

Текущий этап:

- только документация и планирование;
- без переноса production-кода;
- без пользователей;
- без баз данных;
- без секретов;
- без подключения 3x-ui или Xray;
- без deploy.

## Источник: BALAGAN

### Что берем из BALAGAN

- `bot`: текущее поведение Telegram bot, пользовательский сценарий, тексты поддержки, admin flows, диагностика и показ подписки.
- `web`: текущий клиентский сайт и статические страницы.
- `legal`: privacy, oferta, support и другие юридические материалы.
- Текущий production-flow: рабочая цепочка bot -> provisioning -> `balagan-sub` -> customer subscription URL.
- `balagan-sub`: слой совместимости для клиентских подписок и контракт `:2097`.
- 3x-ui adapters: знания о panel client, node handling, правилах синхронизации `subId`/UUID и валидации.
- Скрипты валидации: read-only проверки подписок и согласованности panel, особенно `validate_sub.py`.

### Куда переносим

- `apps/bot`: пользовательский сценарий BALAGAN, команды, тексты и admin command concepts.
- `apps/web`: клиентские web pages BALAGAN и структура публичного сайта.
- `docs/legal`: legal/support/customer policy documents.
- `services/subscriptions`: совместимость `balagan-sub` и текущий subscription contract.
- `services/provisioning`: проверенные идеи 3x-ui adapters, но без write-логики до отдельного решения.
- `scripts/maintenance`: read-only validators и diagnostics.
- `scripts/migration`: dry-run migration helpers только после review и safety gates.

## Источник: StuffNET

### Что берем из StuffNET

- Архитектура billing: границы payment service, balance ledger, reconciliation concepts и provider abstraction.
- Идемпотентность webhook: устойчивые event records, защита от повторной обработки provider events, idempotence keys.
- Реферальная модель: referral code, связь с referrer, reward ledger и момент начисления reward.
- Концепции admin API: admin snapshots, manual credit/debit/grant/revoke/search flows и access control pattern.
- Модели subscriptions/devices/nodes: subscription snapshots, device limits, node selection, panel account records.
- Подход service/repository: разделение storage adapters, business orchestration и transport handlers.
- Подход к тестам: focused tests для payments, subscriptions, webhook idempotency, bot UI, admin flows и security/resilience.

### Куда переносим

- `services/billing`: billing model, payment state machine, idempotency, reconciliation, provider abstractions.
- `services/subscriptions`: subscription snapshots, plan/tariff concepts, expiry/reminder concepts, device-limit rules.
- `services/provisioning`: node/device/panel-account concepts без production panel writes.
- `services/analytics`: audit events, operational events, subscription health reports, reconciliation summaries.
- `apps/admin`: admin API/UI concepts после переработки auth и permissions под BALAGAN-STUFF.
- `apps/bot`: отдельные customer flows только после сверки с BALAGAN copy и production expectations.
- `scripts/migration`: import/reconciliation scripts после утверждения data migration planning.
- `scripts/maintenance`: read-only checks и operational reports.

## Карта целевого репозитория

| Целевой путь | Основной источник | Планируемое содержимое |
| --- | --- | --- |
| `apps/bot` | BALAGAN | Текущий bot UX, customer flow, support text, admin command behavior. |
| `apps/web` | BALAGAN | Публичный сайт, страницы поддержки, legal links, customer-facing content. |
| `apps/admin` | StuffNET | Admin-концепции, snapshots, контролируемые manual actions, будущий admin UI/API. |
| `services/billing` | StuffNET | Модель billing, provider abstraction, payment idempotency, balance ledger. |
| `services/subscriptions` | BALAGAN + StuffNET | Сначала совместимость `balagan-sub`, затем более богатая subscription model. |
| `services/provisioning` | BALAGAN + StuffNET | BALAGAN 3x-ui adapter knowledge + StuffNET node/device concepts, сначала без writes. |
| `services/analytics` | StuffNET + new | Audit events, reconciliation reports, operational metrics. |
| `scripts/migration` | BALAGAN + new | Dry-run imports, mapping reports, future migration tooling. |
| `scripts/maintenance` | BALAGAN + StuffNET | Read-only validators, diagnostics, reconciliation checks. |
| `docs/legal` | BALAGAN | Privacy, oferta, support и customer/legal documentation. |

## Что переносить первым

Первые модули должны быть безопасными, не-production и проверяемыми без воздействия на активных пользователей или инфраструктуру:

1. Модель billing.
2. Модель идемпотентности платежей.
3. Реферальная модель.
4. Admin-концепции.
5. Analytics/audit events.

На старте это должны быть design/code concepts без live provider credentials, production database imports, panel writes или production-интеграции bot.

## Что нельзя переносить сейчас

Нельзя переносить или подключать:

- production users;
- production DB dumps;
- 3x-ui write logic;
- Xray configs;
- real subscription tokens;
- panel credentials;
- provider secrets;
- реальные `.env` файлы;
- active subscription state;
- все, что меняет active subscriptions;
- scripts, которые могут менять 3x-ui, Xray, `balagan-sub`, payments или users.

## Этапы переноса

### Этап 1: Документация и inventory

- Поддерживать чистую структуру репозитория.
- Хранить audit, strategy, rollback и data migration docs в `docs/`.
- Обновлять эту карту модулей при изменении решений.
- Не копировать production code или data.

### Этап 2: Безопасные domain concepts

- Добавить billing, idempotency, referral, admin и audit-event concepts как изолированные модули.
- Использовать только synthetic fixtures.
- Добавить tests до любой интеграции.
- Оставить все provider и panel connections отключенными или отсутствующими.

### Этап 3: Read-only operational tools

- Перенести идеи read-only validation и reconciliation.
- Явно помечать scripts как dry-run/read-only.
- Делать reports по ожидаемым data shapes, а не production mutations.

### Этап 4: Проектирование BALAGAN-compatible subscription layer

- Описать текущий customer subscription contract `balagan-sub`.
- Спроектировать, как `services/subscriptions` может сохранить этот contract.
- Проверить generated subscription output на fixtures до любого live traffic.

### Этап 5: Адаптация bot/web/admin

- Переносить BALAGAN bot/web behavior после уточнения module boundaries.
- Добавлять отдельные StuffNET admin concepts за безопасными permission gates.
- Держать production bot и web в старом BALAGAN до отдельного approval на cutover.

### Этап 6: Планирование миграции

- Подготовить отдельный data migration plan до любого переноса users.
- Описать identity mapping, subscription mapping, payment history mapping, rollback points и validation checks.
- Использовать production snapshots только после явного approval и никогда не коммитить их.

### Этап 7: Решение о production integration

- Отдельно решить, когда и как подключать live payments, 3x-ui, Xray, users, subscriptions и production configs.
- До любых production changes требуются backups, dry-run reports, rollback procedures и pilot.

