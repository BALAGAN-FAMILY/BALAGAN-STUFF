# Автономный Telegram и платёжный контур

Статус: контракт для реализации.

## Продуктовый сценарий

Основной пользовательский путь полностью автоматический:

1. Пользователь выбирает тариф в Telegram-боте.
2. Billing создаёт durable order и получает у платёжного адаптера checkout URL.
3. Бот отправляет пользователю кнопку перехода к внешней оплате.
4. Провайдер присылает webhook; независимо от него Billing сверяет pending
   платежи фоном и по запросу бота.
5. Billing повторно получает payment из API провайдера, проверяет order, валюту
   и точную сумму, сохраняет событие
   идемпотентно и ставит provisioning job.
6. Worker создаёт нового пользователя Core или продлевает существующего.
7. Core распространяет entitlement на все готовые ноды и разрешённые тарифом
   inbound instances.
8. После появления рабочей subscription конфигурации Billing создаёт
   notification; Telegram-бот автоматически отправляет ссылку пользователю.
9. Core самостоятельно приостанавливает истёкший entitlement. Повторная оплата
   восстанавливает тот же Core UUID и стабильную subscription URL.

Администраторские команды для тестов, друзей и поддержки используют тот же
order/provisioning pipeline. Они не являются основным способом выдачи доступа.

## Компоненты и независимость

```mermaid
flowchart LR
  User["Telegram user"] --> Bot["Telegram Bot"]
  Bot -->|"HTTP"| Billing["Billing API"]
  Billing --> Orders[("Billing DB")]
  Billing --> Provider["ЮKassa / Robokassa adapter"]
  Provider -->|"webhook + status API"| Billing
  Billing -->|"admin HTTP API"| Core["BALAGAN Core"]
  Core --> CoreDB[("Core PostgreSQL")]
  Core --> Node["Node Agent and inbound adapters"]
  Bot -->|"poll notifications"| Billing
```

- `core/control-plane` владеет VPN lifecycle, assignments и subscription API.
- `core/billing` владеет тарифами, orders, payment events, entitlement mapping,
  provisioning jobs и notification outbox.
- `core/telegram-bot` является только пользовательским интерфейсом и sender
  уведомлений. Он не получает Core admin key и не пишет в базы напрямую.
- Компоненты не используют shared Python imports и общаются только по HTTP.
- Каждый компонент запускается отдельным непривилегированным systemd-сервисом.

Billing может использовать тот же PostgreSQL server, но отдельную базу и
отдельного database user. Его миграции и backup lifecycle независимы от Core.

## Тарифы

Используются два класса доступа:

| Код | Класс | Период | Цена | Скидка |
| --- | --- | ---: | ---: | ---: |
| `std_m1` | Обычный VPN | 30 дней | 200 ₽ | — |
| `std_m3` | Обычный VPN | 90 дней | 510 ₽ | 15% |
| `std_m12` | Обычный VPN | 365 дней | 1920 ₽ | 20% |
| `reg_m1` | VPN для регионов | 30 дней | 300 ₽ | — |
| `reg_m3` | VPN для регионов | 90 дней | 765 ₽ | 15% |
| `reg_m12` | VPN для регионов | 365 дней | 2880 ₽ | 20% |

`standard` публикует три обычных подключения Нидерландов без CDN. `regions`
добавляет профиль «Белые списки» через CDN, который может быть стабильнее на
мобильном интернете в городах с ограничениями связи. Это характеристика
дополнительного transport, а не гарантия доступности при любой блокировке.

Существующие активные entitlement считаются `regions` до истечения. Покупка
другого класса во время активного срока запрещена; смена доступна после
окончания.

Billing является единственным источником истины для цены. Bot получает тарифы
через API и не хранит собственную копию цен.

Покупка состоит из двух коротких экранов. Сначала Bot показывает только два
класса доступа: «Обычный VPN» и «Для регионов». После выбора класса Bot
запрашивает актуальные plans у Billing и показывает три срока с точной ценой и
скидкой. Поэтому на первом экране нет шести однотипных кнопок, а изменение цены
в Billing автоматически отражается на втором экране.

## Состояния заказа

```text
pending -> paid -> provisioning -> active
       \-> canceled
                provisioning -> retry_wait -> provisioning
                provisioning -> failed
active -> refunded
```

`paid` означает только подтверждённое платёжное событие. Доступ считается
выданным после `active`. Повторные webhook, restart любого процесса и временная
недоступность Core не должны создавать второго пользователя или продлевать
подписку дважды.

## Платёжные адаптеры

Единый interface поддерживает:

- создание checkout с idempotency key;
- получение фактического статуса payment для проверки webhook и reconciliation;
- получение provider payment ID и checkout URL;
- проверку currency и amount;
- дальнейшее добавление refund/status operations.

`yookassa` adapter использует redirect checkout, provider idempotence key и
обратный GET payment перед изменением order. Уведомления ЮKassa не содержат
shared-secret подпись; их подлинность проверяется по актуальному объекту payment
из API, как рекомендует провайдер. Для HTTP Basic Auth URL webhook задаётся в
личном кабинете, поэтому polling pending orders является обязательным резервным
каналом.

`test` adapter имитирует тот же дальнейший pipeline, но может быть включён только при
`APP_ENV=test`. Production-конфигурация с test adapter должна завершать startup
ошибкой. В production выбирается ровно один реальный adapter: `yookassa` или
`robokassa`.

## Идемпотентность и восстановление

- Order имеет внутренний UUID и неизменяемые tariff, amount и currency.
- `(provider, provider_event_id)` уникален.
- Provider payment ID уникален внутри provider.
- Один успешный order создаёт ровно одно entitlement extension.
- Provisioning и notification выполняются из durable outbox с backoff.
- Worker при restart подбирает `paid`, `provisioning` и `retry_wait` jobs.
- Telegram notification помечается отправленным только после успешного API
  ответа Telegram.
- Ошибка доставки одному Telegram ID не останавливает обработку следующих
  notification. Недоставленное уведомление остаётся pending и повторяется.
- Ошибка после оплаты не теряет деньги и не требует ручной выдачи: job остаётся
  в retry и видна администратору.

## Core entitlement contract

Core хранит `expires_at` как часть пользователя и предоставляет операции:

- создание пользователя с `expires_at`;
- установка нового абсолютного `expires_at` для продления;
- автоматический переход `active -> suspended` после истечения;
- восстановление `suspended -> active` с тем же UUID при новой оплате.

При продлении активного пользователя новый срок считается Billing от
`max(now, current_expires_at)`. Core принимает уже вычисленное абсолютное время
и распространяет его на inbound adapters.

## Telegram Bot

- `/start` регистрирует Telegram customer через Billing API.
- «Тарифы» получает планы из Billing.
- «Оплатить» создаёт order и показывает внешний checkout URL.
- Главное меню получает entitlement status и subscription URL из Billing.
- Инструкция показывает Happ и Anywhere и добавляет нативную кнопку копирования
  активной subscription URL.
- После provisioning бот отправляет ссылку автоматически через notification
  outbox.
- `/support`, `/terms` и `/paysupport` доступны до запуска реальных платежей.
- Admin allowlist имеет команды просмотра order, повторного provisioning,
  suspend и служебной выдачи через тот же pipeline.

### Инвариант одного сообщения

Описание профиля Telegram, видимое до `/start`, остаётся отдельным системным
элементом и не создаёт сообщение в чате. После запуска Bot поддерживает ровно
одну свою актуальную карточку с inline-навигацией. При активном entitlement
главное меню первым действием показывает нативную кнопку копирования subscription
URL и кнопку продления с выбором срока текущего тарифа. Если Billing возвращает
несколько записей подписок, раздел «Подписки» показывает для каждой записи одну
строку из двух кнопок: копирование ссылки и продление; кнопка возврата в главное
меню остаётся отдельной строкой. Любая навигация, ошибка, admin-операция и
notification редактирует эту же карточку.

ID сообщения хранится в локальной durable SQLite базе Bot в
`/var/lib/balagan-telegram-bot`. Эта база содержит только Telegram chat/message IDs и
состояние UI; пользователей, платежей и entitlement в ней нет.
`/start` не создаёт новую карточку, если сохранённое сообщение существует. При
миграции со старого двухсообщенческого UI Bot пытается удалить прежнее
приветствие и принимает актуальную карточку как единственную. Если Telegram уже
не разрешает удалить историческое сообщение, новое состояние всё равно больше
не создаёт дополнительных сообщений.

Telegram profile description синхронизируется при startup через Bot API. Оно
содержит приветствие и краткий список функций без вводной строки «Здесь вы
можете» и без ссылки в пункте поддержки.

### Telegram admin panel

Админ-панель видна только customer с `is_admin = TRUE` в Billing. Bot проверяет
флаг перед показом панели и каждым действием, а Billing повторяет проверку по
заголовку `X-Actor-Telegram-Id` для всех `/internal/v1/admin/*` endpoints.
Проверка флага выполняется на каждом callback и FSM-шаге, а не только
при открытии меню. Панель переносит из StuffNET паттерны закрытого
inline-меню, поиска пользователя и пошагового ввода, но сохраняет
клиентское оформление BALAGAN.

Первая версия панели показывает:

- сводку customers, активных entitlement и provisioning retry;
- поиск customer по Telegram ID или `@username`;
- карточку customer со статусом, тарифом и закрытой нативной кнопкой копирования
  персональной subscription URL;
- служебную выдачу `m1`, `m3` и `m12` через обычный durable order;
- suspend entitlement через Billing и Core с записью в Core audit log;
- статус конкретной выдачи.

Для уже известного customer получателя можно указать Telegram ID или `@username`
как в пошаговой панели, так и в `/grant`.
Нового customer панель создаёт автоматически по числовому Telegram ID; Telegram
Bot API не позволяет надёжно найти произвольного пользователя по username.
Каждый экран выбора тарифа получает одноразовый idempotency token, поэтому
повторный callback одного экрана возвращает прежний order и не продлевает доступ
дважды. После создания order администратор может обновлять его фактический
статус до `active` или увидеть автоматический `retry_wait`.

Баланс, ручное списание и StuffNET-specific device operations не
переносятся: таких доменных сущностей нет в текущем Billing BALAGAN.

## Production gates

До реальных платежей обязательно:

1. получить production credentials ЮKassa;
2. сверять webhook с объектом payment из API ЮKassa;
3. настроить публичный HTTPS webhook route в личном кабинете и rate limiting;
4. проверить успешный, отменённый, повторный и поддельный webhook;
5. согласовать чеки, оферту, возвраты и требования 54-ФЗ;
6. заменить ранее переданный Telegram token и хранить новый только на сервере;
7. проверить backup/restore Billing DB и внешний alert channel;
8. отдельно принять риск правил Telegram для внешней оплаты цифровой услуги.

До прохождения gates разрешён только `test` adapter без реального списания.
