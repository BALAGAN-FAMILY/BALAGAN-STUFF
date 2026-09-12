# BALAGAN Billing

Billing также является source of truth партнёрской программы: migration
`billing_0005`, неизменяемая атрибуция customers, recurring rewards, refund и
payout journal. Полный контракт описан в `docs/affiliate.md`.

Независимый Billing API для Telegram UI: тарифы, durable orders, payment events,
provisioning retry и notification outbox. Он обращается к Core только по HTTP и
не импортирует его код.

Реализованы `yookassa` и изолированный `test` payment adapter. Production
запускается с `BALAGAN_BILLING_PROVIDER=yookassa`, shop ID и secret key из
серверного env-файла. Секрет маскируется Pydantic и не хранится в Git. `test`
adapter запускается исключительно с `BALAGAN_BILLING_APP_ENV=test`.

Billing слушает `127.0.0.1:8090`. Service-key API доступен только по loopback,
а Nginx публикует лишь checkout webhook path под `/billing/`.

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

Каждый подтверждённый order добавляет свою длительность к большему из текущего
срока и текущего времени. Несколько оплат, подтверждённых до завершения worker,
резервируют срок последовательно под блокировкой customer row; при обработке
каждый job ещё раз добавляет ровно свою длительность к фактическому entitlement.
Поэтому retry или иной порядок jobs не может сократить доступ или потерять одно
из оплаченных продлений.

При продлении Core намеренно возвращает URL с маркером
`<stable-token-redacted>`, поскольку raw subscription token хранится только в
момент создания пользователя. Billing заменяет этот маркер ранее сохранённой
стабильной subscription URL того же Telegram-пользователя. Если валидной ссылки
ещё нет, job остаётся в retry вместо выдачи битой ссылки.

Версия Billing с продлением требует Core с endpoint
`PUT /api/v1/users/{user_id}/entitlement` и применёнными Core migrations
`0002`/`0003`. Обновление этих компонентов выполняется как единый release gate.

Служебный `/grant` Telegram-администратора создаёт отдельный `admin` order и
использует тот же provisioning pipeline, но никогда не создаёт внешний payment;
прямого обхода Billing и Core lifecycle нет.

Закрытые `/internal/v1/admin/*` endpoints требуют одновременно `X-Service-Key`
и `X-Actor-Telegram-Id` customer с `is_admin = TRUE`, затем дают Telegram admin panel сводку,
поиск customer, служебную выдачу и suspend. Выдача создаёт обычный order и
provisioning job, suspend вызывает Core API; обе операции пишутся в
Core audit log с actor Telegram ID. Полная subscription URL не возвращается
поисковому admin endpoint. Выдача по новому числовому Telegram ID автоматически
создаёт customer, а повтор одного idempotency key не создаёт второй job или
вторую запись аудита. Панель читает фактический order status через закрытые
service-key endpoints.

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
