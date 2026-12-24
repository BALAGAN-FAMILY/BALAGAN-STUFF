# BALAGAN Billing

[Заказ и выдача](../../docs/payments.md) · [Продление конкретной подписки](../../docs/customer-paid-renewals.md) · [Партнёрская программа](../../docs/affiliate.md) · [Схема Billing](../../docs/database.md)

Для локальных заказов выберите тестовое окружение и тестового плательщика.
При разборе оплаты сопоставляйте заказ, событие провайдера и задание выдачи.
[Диагностика очереди](../../docs/operations.md)

Billing также является source of truth партнёрской программы: migration
`billing_0005`, неизменяемая атрибуция customers, recurring rewards, refund и
payout journal. Полный контракт описан в `docs/affiliate.md`.

Billing также управляет скидочными промокодами независимо от партнёрской
программы. Администратор создаёт их в Telegram-панели, задаёт процент, срок в
часах и лимит; срок `0` означает бессрочный промокод. Order хранит исходную
цену, скидку и итоговую сумму. Применение
резервируется при создании order, фиксируется после оплаты и освобождается при
отмене.

Независимый Billing API для Telegram UI: тарифы, durable orders, payment events,
provisioning retry и notification outbox. Он обращается к Core только по HTTP и
не импортирует его код.

Реализованы `yookassa` и изолированный `test` payment adapter. Production
запускается с `BALAGAN_BILLING_PROVIDER=yookassa`, shop ID и secret key из
серверного env-файла. Секрет маскируется Pydantic и не хранится в Git. `test`
adapter запускается исключительно с `BALAGAN_BILLING_APP_ENV=test`.

Billing слушает `127.0.0.1:8090`. Service-key API доступен только по loopback,
а Nginx публикует лишь checkout webhook path под `/billing/`.

При запросе списка подписок Billing сверяет истёкшие записи с Core по их
`core_subscription_id`. Окончательно удалённые в Core подписки получают статус
`deleted` в Billing и больше не попадают в Telegram-меню и счётчик подписок.
Перед созданием заказа на продление Billing отдельно проверяет состояние Core;
состояния `deleting` и `deleted` не допускают открытия платежа даже по старой
кнопке бота. Данные заказов и оплаченных платежей при этом сохраняются для
разбора и возврата; эта проверка не погашает уже оплаченные ошибочные заказы.

## ЮKassa

Создание платежа использует HTTP Basic Auth, `capture=true`, redirect checkout,
RUB и UUID order как `Idempotence-Key`. Сначала durable order коммитится в БД,
а затем создаётся внешний payment: повтор после сетевой ошибки возвращает тот же
payment у ЮKassa и не создаёт второе списание.

Успех никогда не принимается из тела webhook на доверии. Billing запрашивает
`GET /v3/payments/{payment_id}` и сверяет provider payment ID, внутренний
`metadata.order_id`, точную сумму, валюту, `paid=true`, `status=succeeded` и
production-флаг. После этого уникальный payment event создаёт ровно один job.
Отмена сохраняется идемпотентно и не запускает provisioning.

URL webhook: `https://core.balaganet.site/billing/webhooks/yookassa`. Для
интеграции по shop ID + secret key ЮKassa разрешает настроить этот URL только в
личном кабинете. Работоспособность не зависит от доставки webhook: Billing раз
в несколько секунд сверяет pending orders с API, а кнопка бота «Проверить
оплату» запускает немедленную сверку.

## Автоматический сценарий

1. Bot регистрирует customer и создаёт order через service-key API.
2. Пользователь переходит на checkout ЮKassa и оплачивает заказ.
3. Webhook, фоновая сверка или кнопка проверки подтверждает payment через API.
4. Worker с backoff вызывает идемпотентный Core API.
5. После успешного provisioning notification становится доступен боту.
6. Bot отправляет subscription URL и подтверждает notification.

Worker изолирует ошибки сверки платежей и provisioning друг от друга. Временная
недоступность PostgreSQL, Core или платёжного провайдера логируется, после чего
цикл продолжает работу с ограниченным exponential backoff до 30 секунд. Поэтому
краткий перезапуск зависимости не требует ручного рестарта Billing.

Для каждой активной подписки worker планирует durable Telegram-напоминания за
24 часа, 6 часов и 1 час до окончания. Записи имеют время доступности и
уникальны по подписке и порогу, поэтому restart не создаёт дубликаты.

Каждый подтверждённый order создаёт независимую Core subscription внутри
единственного Core user соответствующего Telegram account: стабильный token,
client credentials на всех подходящих inbound и срок
`момент подтверждения + длительность тарифа`. Предыдущие подписки customer не
продлеваются и не меняют уровень доступа новой. Billing сохраняет nullable
`subscriptions.core_subscription_id`. Deployment backfill связывает все
исторические строки, чьи сохранённые URL соответствуют Core token hashes; сами
URL, токены, сроки и клиенты не изменяются.

Повторная обработка одного job безопасна: Core idempotency key основан на order
ID и возвращает ту же созданную identity. Ответ создания обязан содержать raw
subscription URL; redacted URL не подменяется ссылкой другой подписки и оставляет
job в retry.

Служебный `/grant` Telegram-администратора создаёт отдельный `admin` order и
использует тот же provisioning pipeline, но никогда не создаёт внешний payment;
прямого обхода Billing и Core lifecycle нет.

Закрытые `/internal/v1/admin/*` endpoints требуют одновременно `X-Service-Key`
и `X-Actor-Telegram-Id` customer с `is_admin = TRUE`, затем дают Telegram admin panel сводку,
поиск customer, служебную выдачу и suspend. Выдача создаёт обычный order и
provisioning job, suspend вызывает Core API для всех связанных активных
подписок; обе операции пишутся в
Core audit log с actor Telegram ID. Полная subscription URL не возвращается
поисковому admin endpoint. Выдача по новому числовому Telegram ID автоматически
создаёт customer, а повтор одного idempotency key не создаёт второй job или
вторую запись аудита. Панель читает фактический order status через закрытые
service-key endpoints.

Для refresh админ-панель вызывает Billing
`POST /internal/v1/admin/refresh-jobs` с `scope=admins|all`. Billing проверяет
оператора и передаёт Core актуальные Telegram ID из `customers.is_admin` только
для `admins`; ключ Core остаётся внутри Billing. Статус доступен через
`GET /internal/v1/admin/refresh-jobs/{job_id}`. Фоновое задание и защита от
повторного массового запуска хранятся в Core, а не в памяти бота.

Партнёра можно удалить через admin API, пока у него нет привязанных customers.
При наличии приглашённых удаление возвращает конфликт: для прекращения новых
привязок используется отключение партнёра. Telegram-команда создания принимает
как числовой Telegram ID, так и `@username` уже зарегистрированного customer.

Suspend не удаляет billing subscription: запись получает статус `suspended`,
но сохраняет оплаченный срок, тариф и стабильную subscription URL. Публичная
карточка customer возвращает эти данные вместе с `entitlement_status=suspended`,
чтобы главное меню отличало остановленный доступ от отсутствующей подписки.
Пользовательский endpoint списка подписок исключает `suspended`, поэтому после
остановки запись исчезает именно из вкладки «Подписки».

Тарифы «Обычный VPN»: 30 дней — 200 ₽, 90 дней — 510 ₽, 365 дней —
1920 ₽. Тарифы «Для регионов»: 30 дней — 300 ₽, 90 дней — 765 ₽,
365 дней — 2880 ₽. Значения `price_rubles` и `amount_rubles` хранятся в
рублях; адаптер ЮKassa переводит их в копейки только на внешней границе.
Telegram identifiers хранятся как PostgreSQL `BIGINT`: современные user/chat ID
могут превышать диапазон 32-битного `INTEGER`.

## Локальная проверка

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e './core/billing[dev]'
.venv/bin/alembic -c core/billing/alembic.ini upgrade head
.venv/bin/pytest core/billing/tests
.venv/bin/ruff check core/billing/src core/billing/tests
```

Секреты из `.env.example` являются placeholders. Реальные service keys и
provider credentials не хранятся в Git.
