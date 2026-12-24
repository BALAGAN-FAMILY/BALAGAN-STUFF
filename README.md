# BALAGAN

BALAGAN управляет покупкой, продлением и выдачей VPN-подписок через Telegram.
Один клиент может иметь несколько подписок. Каждая получает отдельную ссылку.
По ссылке приложение скачивает конфигурации, затем подключается к выбранной VPN-ноде.

## Как проходит запрос

1. Пользовательский бот обращается к Billing за тарифами, заказом и состоянием оплаты. Billing сверяет платёж с ЮKassa и ставит выдачу доступа в очередь.
2. Core хранит состояние подписки и назначений в PostgreSQL. Node Agent устанавливает исходящее WSS-соединение с Core и передаёт команды локальным VPN Agent. Агенты работают с 3x-ui и возвращают результат.
3. Core собирает подписку и синхронизирует её с выделенным сервером выдачи. Billing проверяет готовность доставки. Бот передаёт пользователю URL подписки.
4. Family-бот обращается к Core по отдельному API. Он управляет семейными подписками и даёт уполномоченным администраторам доступ к ротации ноды.

[Архитектура и границы сервисов](docs/architecture.md) · [Состояние развёртывания](docs/current-state.md) · [Справочник API](docs/backend.md)

## Как внести изменение

Репозиторий публичный. Создавайте рабочую ветку от актуальной `main` и открывайте
pull request. Для слияния требуется завершённое ревью Codex последнего коммита
без открытых замечаний. Если ревью не запустилось, участник с доступом к Codex
может написать `@codex review` в PR. [Как проверить статус ревью](docs/ci-cd.md#обязательное-ревью-codex)

После слияния в `main` GitHub Actions запускает CI и при успехе публикует
образы в GHCR. Для развёртывания на серверах проверьте [совместимость манифеста с ролью Ansible](docs/deployment.md#выпуск-из-ghcr).
Эксплуатационное состояние и отдельные
deployment overrides описаны в [docs/current-state.md](docs/current-state.md).

## С чего начать

- **Разработчику** — [архитектура](docs/architecture.md), [настройки компонентов](docs/configuration.md), [API](docs/backend.md) и [изменения схемы](docs/database.md).
- **Оператору** — [проверка окружения](docs/current-state.md), [диагностика](docs/operations.md), [критерии выпуска](docs/release-checklist.md) и [восстановление](docs/postgres-recovery.md).
- **Поддержке** — [оплата](docs/payments.md), [выдача ссылки](docs/subscription.md), [продление](docs/customer-paid-renewals.md) и [восстановление меню](docs/bot-chat-recovery.md).

## Карта проекта

| Задача | Код и инструкции |
|---|---|
| Изменить жизненный цикл подписки | [Core](core/control-plane/), [выдача подписок](docs/subscription.md), [команды и повторы](docs/provisioner.md) |
| Разобраться с оплатой или продлением | [Billing](core/billing/), [платежи](docs/payments.md), [продление](docs/customer-paid-renewals.md), [партнёры](docs/affiliate.md) |
| Изменить интерфейс Telegram | [Основной бот](core/telegram-bot/), [Family](core/family-bot/), [сценарии](docs/commerce-and-telegram.md), [восстановление меню](docs/bot-chat-recovery.md) |
| Проверить доступ к семейным подпискам | [Проверка владельца](docs/family-owner-verification.md) |
| Разобраться с данными | [Схема БД](docs/database.md), [роли](docs/database-role-isolation.md), [финансовая выгрузка](docs/finance-export.md) |
| Добавить или обновить ноду | [Агенты](nodes/), [профили](docs/vpn.md), [Ansible](nodes/ansible/README.md), [пробное развёртывание](docs/canary-deployment.md) |
| Заменить сервер | [Ротация](docs/node-rotation.md), [worker](infra/node-rotation-worker/), [Terraform](infra/terraform/cloudcore/), [ADR 0038](docs/adr/0038-openstack-disk-clone.md) |
| Проверить протокол | [Контракты](contracts/), [Core–Node E2E](tests/e2e/README.md) |
| Выпустить релиз | [CI и GHCR](docs/ci-cd.md), [развёртывание](docs/deployment.md), [Ansible Core](infra/ansible/README.md) |
| Разобрать оповещение или восстановить данные | [Диагностика](docs/operations.md), [резервные копии и восстановление](docs/postgres-recovery.md) |
| Найти обоснование решения | [Архитектурные решения](docs/adr/), [восстановление исходников](docs/git-and-recovery.md), [приоритеты](docs/roadmap.md) |

В `core/` находятся действующие приложения. Корневые `backend/`, `provisioner/`,
`telegram_bot/` и `sub_hub/` сохраняют прежнюю реализацию и её тесты.
Для выбора рабочего компонента сверяйтесь с [картой сервисов](core/README.md).

## Локальная проверка

Из корня проекта в Bash с Python 3.12 выполните следующие команды для проверки
Core, агентов и локальных интеграционных сценариев.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e './core/control-plane[dev]' -e './nodes/node-agent[dev]' -e './nodes/vpn-agent[dev]'
python -m pip install -r nodes/ansible/requirements-dev.txt Jinja2
python -m pytest core/control-plane/tests
python -m pytest nodes/node-agent/tests
python -m pytest nodes/vpn-agent/tests
python -m pytest tests/e2e nodes/ansible/tests nodes/ansible/rotation/tests
```

Для остальных пакетов используйте [матрицу CI](.github/workflows/ci.yml).
Для локального Compose подготовьте отдельные тестовые реквизиты, роли БД и CA
по [инструкции развёртывания](docs/deployment.md).

## Правила безопасности

Нельзя коммитить:

- реальные `.env` файлы;
- секреты, токены, пароли;
- production-конфиги серверов и нод;
- приватные ключи (`.pem`, `.key`);
- дампы баз данных и бэкапы.

Ротация VPS проверяет тестовую identity через действующий Core: mTLS WSS,
capabilities и read-only node.probe обязательны перед выдачей ссылки, вместе
с двумя тестами выхода через Helsinki. См. [описание ротации](docs/node-rotation.md)
и [ADR 0036](docs/adr/0036-rotation-core-readiness.md).
