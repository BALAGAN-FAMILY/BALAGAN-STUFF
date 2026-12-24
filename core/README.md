# Сервисы Core

| Каталог | Ответственность | Где проверять |
|---|---|---|
| [control-plane](control-plane/) | Доступ, команды, состояние нод, выдача и репликация профилей, управление ротацией | [API](../docs/backend.md), [схема БД](../docs/database.md) |
| [billing](billing/) | Клиенты, оплата, права по тарифу, постановка задач выдачи, уведомления | [Платежи](../docs/payments.md), [продления](../docs/customer-paid-renewals.md) |
| [telegram-bot](telegram-bot/) | Покупатель и администратор сервиса работают через Billing | [Telegram](../docs/commerce-and-telegram.md) |
| [family-bot](family-bot/) | Семейные подписки и управление заменой сервера через Core | [Проверка владельца](../docs/family-owner-verification.md), [ротация](../docs/node-rotation.md) |
| [finance-exporter](finance-exporter/) | Периодическая финансовая выгрузка | [Финансовый экспорт](../docs/finance-export.md) |

[Локальный Compose](../docker-compose.yml) включает PostgreSQL, Core, Billing
и основной бот по умолчанию. Профиль `family` добавляет Family-бота, `node` —
агентов. В промышленном развёртывании отдельно работают Nginx и
[worker ротации](../infra/node-rotation-worker/). Таймер финансовой выгрузки
запускается на хосте. [Состав работающего окружения](../docs/current-state.md)

Для изменения API проверьте вызывающий клиент, схему запроса, модель ответа и
обработку повтора. При обновлении БД выполните миграции соответствующего сервиса
в тестовой базе и проверьте запуск с ограниченными правами.
