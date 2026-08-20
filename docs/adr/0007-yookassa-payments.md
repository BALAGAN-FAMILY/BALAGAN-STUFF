# ADR 0007: ЮKassa как production payment provider

**Статус:** Принято

**Дата:** Август 2026

## Контекст

Автономный Billing и Telegram Bot уже проводят тестовый order через durable
payment event, provisioning job, Core entitlement и notification outbox. Для
реальных платежей нужен provider с redirect checkout, идемпотентным API и
восстановлением после потери webhook. Оператор выбрал ЮKassa и передал
production credentials вне репозитория.

Интеграция ЮKassa с shop ID и secret key использует HTTP Basic Auth. В этом
режиме URL уведомлений настраивается в личном кабинете, а не через API.
Уведомление не содержит shared-secret подпись; официальная схема предлагает
проверять актуальный объект payment через API или адрес источника.

## Принятое решение

1. Production Billing использует один adapter `yookassa`; `test` adapter
   разрешён только при `APP_ENV=test`.
2. Durable order создаётся до внешнего запроса. Его UUID передаётся ЮKassa как
   `Idempotence-Key` и `metadata.order_id`.
3. Платёж создаётся одностадийно (`capture=true`) в RUB со сценарием redirect.
4. Webhook считается только сигналом для проверки. Перед изменением order
   Billing выполняет `GET /v3/payments/{id}` и сверяет provider ID, внутренний
   order ID, точную сумму, валюту, `paid`, `status` и production-флаг.
5. Billing периодически сверяет pending payments. Кнопка «Проверить оплату»
   запускает ту же проверку немедленно, поэтому потеря webhook не требует
   ручной выдачи.
6. Успех и отмена записываются идемпотентно. Служебный admin grant создаёт
   `admin` order и никогда не обращается к ЮKassa.
7. Secret key хранится только в root-readable серверном env-файле и не попадает
   в Git, логи, payment events или Telegram.

## Альтернативы

- Robokassa как первый production adapter.
- Доверять полям входящего webhook без запроса статуса.
- Делать webhook единственным каналом подтверждения.
- Использовать официальный Python SDK вместо прямого HTTP adapter.

## Почему отклонены

Robokassa не выбрана оператором. Доверие телу webhook не подтверждает источник
и позволяет подделать сумму или статус. Единственный webhook создаёт ручной
аварийный процесс при потере доставки. Для используемых двух операций
(`POST /payments`, `GET /payments/{id}`) небольшой typed HTTP adapter проще для
аудита и не добавляет лишнюю runtime-зависимость.

## Последствия

- Публичный endpoint:
  `https://core.balaganet.site/billing/webhooks/yookassa`.
- URL нужно один раз указать в личном кабинете ЮKassa для событий
  `payment.succeeded` и `payment.canceled`.
- Без webhook выдача всё равно автоматична, но может задержаться до следующего
  polling interval.
- До коммерческого запуска оператор обязан зафиксировать применимую схему
  чеков/54-ФЗ, оферту и процесс возврата; это не решается payment adapter.
