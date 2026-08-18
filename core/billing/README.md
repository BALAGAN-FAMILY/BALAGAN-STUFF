# BALAGAN Billing

Независимый Billing API для Telegram UI: тарифы, durable orders, payment events,
provisioning retry и notification outbox. Он обращается к Core только по HTTP и
не импортирует его код.

Сейчас реализован только `test` payment adapter. Он запускается исключительно с
`BALAGAN_BILLING_APP_ENV=test`; production startup завершается ошибкой, пока не
выбран и не настроен адаптер `yookassa` или `robokassa`.

В тестовом deployment Billing слушает только `127.0.0.1:8090`. Service-key API
и тестовое подтверждение доступны только по loopback. Bot показывает кнопку
тестовой оплаты только разрешённым Telegram ID, а Billing независимо проверяет
тот же allowlist.

## Автоматический тестовый сценарий

1. Bot регистрирует customer и создаёт order через service-key API.
2. Разрешённый администратор нажимает закрытый Telegram callback.
3. Billing проверяет Telegram ID и сохраняет уникальный payment event и job.
4. Worker с backoff вызывает идемпотентный Core API.
5. После успешного provisioning notification становится доступен боту.
6. Bot отправляет subscription URL и подтверждает notification.

Каждый подтверждённый order добавляет свою длительность к большему из текущего
срока и текущего времени. Несколько оплат, подтверждённых до завершения worker,
резервируют срок последовательно под блокировкой customer row; при обработке
каждый job ещё раз добавляет ровно свою длительность к фактическому entitlement.
Поэтому retry или иной порядок jobs не может сократить доступ или потерять одно
из оплаченных продлений.

Версия Billing с продлением требует Core с endpoint
`PUT /api/v1/users/{user_id}/entitlement` и применёнными Core migrations
`0002`/`0003`. Обновление этих компонентов выполняется как единый release gate.

Служебный `/grant` Telegram-администратора создаёт admin order и использует тот
же provisioning pipeline; прямого обхода Billing и Core lifecycle нет.

Закрытые `/internal/v1/admin/*` endpoints дают Telegram admin panel сводку,
поиск customer, служебную выдачу и suspend. Выдача создаёт обычный order и
provisioning job, suspend вызывает Core API; обе операции пишутся в
`admin_actions` с actor Telegram ID. Полная subscription URL не возвращается
поисковому admin endpoint. Выдача по новому числовому Telegram ID автоматически
создаёт customer, а повтор одного idempotency key не создаёт второй job или
вторую запись аудита. Панель читает фактический order status и последние
`admin_actions` через закрытые service-key endpoints.

Тарифы: 30 дней — 200 ₽, 90 дней — 450 ₽, 365 дней — 1500 ₽.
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
