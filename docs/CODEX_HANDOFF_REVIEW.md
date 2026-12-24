# BALAGAN: handoff review для следующего Codex

> Исторический документ. Для работы с актуальной версией сверяйтесь с [состоянием системы](current-state.md), [архитектурой](architecture.md) и [диагностикой](operations.md).

Дата проверки: 2026-09-07
Ветка: `codex/mvp-baseline-stage-0`
Последний коммит: `89312c7`

## Цель изменений

Проект переводился с UUID-идентификаторов на числовые `BIGINT` identity ID,
связь Core и Billing должна выполняться только через `telegram_id`, в Billing
нужно поддержать несколько подписок одного пользователя, удалить `admin_actions`,
запускать сервисы только через Docker и подготовить развёртывание Core на пустом
Ubuntu VPS через Ansible.

## Что сделано

### Billing

- В `core/billing` первичные ключи и внутренние внешние ключи переведены на
  автоинкрементные `BIGINT`.
- `customers` идентифицируется через уникальный `telegram_id`; `core_user_id`
  отсутствует.
- Добавлена отдельная таблица `subscriptions`:
  `id`, `telegram_id`, `status`, `plan_code`, `subscription_url`,
  `issued_at`, `expires_at`, `created_at`, `updated_at`, `issued_by`.
- Один `telegram_id` может иметь любое количество строк подписок.
- `orders.subscription_id` указывает на конкретную выданную подписку.
- Billing при расчёте entitlement выбирает максимальный `expires_at` среди
  активных подписок и передаёт одну дату в Core.
- `admin_actions` удаляется миграцией `billing_0007`.
- События, notifications и provisioning jobs оставлены как рабочие очереди,
  а не как замена истории подписок.
- В модели цены называются `price_rubles`/`amount_rubles`. На внешней границе
  YooKassa сумма умножается на 100 для копеек. Значения seed-планов нужно
  отдельно перепроверить и изменить владельцу продукта.

### Core

- `core/control-plane` также использует `BIGINT` identity ID.
- Core-пользователь имеет одну строку `users` на `telegram_id`.
- Core хранит агрегированное entitlement пользователя: статус, access tier и
  максимальную дату окончания. Отдельных Billing subscriptions в Core нет.
- Billing ищет Core user через
  `GET /api/v1/users/by-telegram-id/{telegram_id}` и создаёт его через
  idempotent API при первой успешной выдаче.
- `vpn_nodes`, `inbound_instances`, assignments, commands, outbox, reports и
  audit log используют числовые DB ID.
- Node control protocol `/control/v1` принимает числовой `node_id`, `user_id` и
  `command_id`; сертификат node содержит числовой ID в CN.
- Core остаётся Source of Truth для VPN entitlement и желаемого состояния нод.

### Telegram bot

- В меню добавлен пункт «Подписки».
- По нажатию бот запрашивает Billing по `telegram_id` и показывает все подписки,
  их plan code, статус, дату окончания и источник выдачи.
- Бот не обращается к PostgreSQL напрямую.

### Node agent и контракты

- Исходящие сообщения node-agent сериализуют числовой `node_id`.
- `traffic_report` сериализует числовой `user_id`.
- Ответы enrollment/rotation принимают числовой `node_id`, локально он может
  храниться строкой в state-файле.
- Legacy adapter может использовать строковое представление user ID в URL/API
  3x-ui; это транспортная граница, не DB ID.
- JSON Schema для envelope, command ledger и control messages обновлены под
  числовые ID.

### Docker

- Добавлены Dockerfile для Core, Billing, Telegram bot, PostgreSQL и node agents.
- Все эти контейнеры запускаются от `uid/gid 10001 balaganshik`, не от root.
- UID/GID зафиксированы явно, чтобы Core мог читать приватный CA key с host
  volume group permissions.
- PostgreSQL пользователь внутри БД: `postgres`; имя БД: `balagan` и
  `balagan_billing`.
- PostgreSQL, Core и Billing наружу привязаны только к localhost.
- Node containers запускаются через Compose profile `node`.

### Ansible Core deployment

Главный playbook:
`infra/ansible/playbooks/deploy-core.yml`.

Роли:

- `core_prepare`: Ubuntu 22.04+, Docker Engine/Compose, Nginx, Certbot, UFW,
  пользователь и каталоги.
- `core_tls`: приватный Core CA, Let's Encrypt через webroot, Nginx HTTPS,
  WSS и mTLS routes.
- `core_deploy`: checkout репозитория, Vault-rendered `.env`, запуск Postgres,
  Core, Billing и Telegram bot.
- `core_backup`: ежедневный `pg_dump` обеих баз через systemd timer, хранение
  локальных backup-файлов 30 дней.

Секреты не должны попадать в Git. Используется приватный файл с Ansible Vault;
пример находится в `infra/ansible/inventory/core-vars.yml.example`.

## Фактическая схема связи

```text
Telegram user
    |
    | telegram_id
    v
Billing customers --------------------> Core users
Billing subscriptions                  one Core user
    |                                   max expires_at
    +--> orders/payments/notifications

Core users/assignments/commands/outbox
    |
    | outbound WSS + mTLS
    v
Node Agent -> local legacy adapter -> 3x-ui/Xray
```

Между `balagan_billing` и Core нет SQL foreign key. Связь логическая, через
`telegram_id` и HTTP API. `subscription.id` не должен использоваться как Core
user ID.

## Проверки, которые прошли

- Billing tests: `29 passed`.
- Core lifecycle/gateway/enrollment tests: `21 passed`.
- Node-agent control/service tests: `10 passed, 1 deselected`.
- Docker Compose YAML/config validation прошла.
- Ansible YAML-файлы разобраны через PyYAML.
- Docker images `postgres`, `core`, `billing` собраны.
- Локальный Compose stack запущен:
  Postgres healthy, Core `/health` и Billing `/health` отвечают `200`.
- Проверено выполнение Core и Billing внутри контейнеров от
  `uid=10001(balaganshik) gid=10001(balaganshik)`.
- В локальной БД проверено: Core migration `0006`, Billing migration
  `billing_0007`, таблица `subscriptions` существует, `admin_actions` отсутствует.
- Реальный VPS, публичный DNS, Let's Encrypt и настоящий node WSS/mTLS handshake
  в этой проверке не выполнялись.

## Важные ограничения и риски

### Критично перед production

1. **Миграции не переносят существующие данные.**
   `0006` Core и `billing_0007` намеренно отказываются работать, если в старых
   таблицах есть строки. Они подходят для чистого VPS/пустой БД. Для существующей
   production БД нужна отдельная миграция с mapping UUID -> bigint и backup,
   либо явно подтверждённое уничтожение старой БД.

2. **Настоящее соединение ноды ещё не доказано.**
   Unit/integration tests проверяют protocol boundary, но не проверяют реальный
   внешний WSS через Nginx с сертификатом Let's Encrypt и Core CA. После deploy
   нужно enroll одну тестовую ноду, дождаться capability/heartbeat и проверить
   создание клиента через node-agent.

3. **YooKassa требует реальные секреты.**
   Production Ansible теперь передаёт `shop_id` и `secret_key` через Vault.
   Без них Billing не должен запускаться с `provider=yookassa`.

### Существенно, но не блокирует локальный MVP

4. Исторические документы `docs/database.md`, `docs/HANDOFF_CODEX.md` и часть
   старых документов описывают UUID/копейки и legacy Backend. Их нельзя считать
   источником истины для текущего Core MVP; ориентироваться нужно на актуальный
   код, ADR 0006 и текущие migrations.

5. Старые каталоги `backend`, `telegram_bot`, `sub_hub`, `provisioner` остаются
   в репозитории. Текущий Compose запускает новый `core/*` runtime. Перед
   дальнейшим удалением нужно подтвердить, что legacy каталоги больше не нужны.

6. В Compose для Core/Billing пока нет полноценного HTTP healthcheck; зависимости
   используют `service_started` или PostgreSQL healthcheck. Для production стоит
   добавить healthchecks и `condition: service_healthy`, чтобы исключить гонки
   при холодном старте.

7. Политика очистки логов и command history не реализована. Backup retention
   30 дней относится только к dump-файлам. Срок хранения audit/notifications/
   outbox/commands нужно утвердить отдельно, затем добавить безопасную retention
   job с защитой от удаления незавершённых записей.

8. Docker group для host-пользователя даёт право управлять Docker и фактически
   является root-equivalent на host. Это принято ради запуска Compose от
   `balaganshik`; контейнеры при этом rootless по UID/GID.

9. Полный тестовый набор нельзя объявлять зелёным на Windows: часть node-agent
   тестов зависит от Unix permissions/symlink behavior, а некоторые dev-зависимости
   отсутствуют локально. Это не заменяет Linux CI.

## Рекомендуемый следующий порядок

1. На отдельном чистом VPS проверить Ansible с `--syntax-check` и `--check`.
2. Выполнить deploy только после проверки DNS и SSH host key.
3. Проверить Core/Billing `/health`, migration versions и container identities.
4. Создать короткоживущий enrollment token через Core admin API.
5. Развернуть одну VPN-ноду, выполнить enrollment node-agent и проверить mTLS WSS.
6. Проверить heartbeat, capability report, command ACK/result и desired-state.
7. Создать одного тестового пользователя, выдать подписку и проверить цепочку:
   Billing -> Core entitlement -> command -> 3x-ui/Xray -> subscription output.
8. Только после этого подключать YooKassa production и остальные ноды.
9. Отдельно принять решение по data migration, retention policy и удалению legacy
   каталогов/документации.

## Коммиты текущего этапа

- `86b179f` — числовые ID, telegram_id, несколько Billing subscriptions, bot UI.
- `16ebece` — Ansible Core deployment, TLS, backups, Docker wiring, migration fixes.
- `a2bfa8a` — фиксированный UID/GID `balaganshik` в образах и Ansible.
- `89312c7` — YooKassa secrets через Ansible Vault.

## Что передать следующему Codex

Считать этот файл handoff-контекстом, но перед изменениями всё равно проверить
git status и последние migrations. Не трогать реальные серверы без отдельного
подтверждения пользователя. Не добавлять в Git `.env`, Vault secrets, private CA,
дампы БД или `Инструкция.txt`.
