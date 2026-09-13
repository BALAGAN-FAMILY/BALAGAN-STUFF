# ADR 0015: Один Core user с несколькими подписками

**Статус:** Принято
**Дата:** Сентябрь 2026

## Контекст

Промежуточная модель ADR 0014 создавала отдельную строку Core `users` для каждой
покупки. Она обеспечивала разные ссылки, но дублировала Telegram identity и
усложняла поиск аккаунта, администрирование и агрегированную статистику.

## Принятое решение

`users` хранит аккаунт с уникальным nullable `telegram_id`. Один user владеет
несколькими `subscriptions`; каждая subscription содержит lifecycle, тариф,
срок и generation. Token hashes вынесены в `subscription_tokens`, а assignments,
commands, configs и traffic counters относятся к конкретной subscription.

Node protocol пока сохраняет исторические поля `user_id` и `user_generation`.
В них передаются `subscription.id` и `subscription.generation`. Миграция сохраняет
старые identity ID, поэтому локальные adapters видят прежние ключи и не создают
новые UUID.

## Миграция данных

Существующая таблица `users` переименовывается в `subscriptions` с сохранением
ID и lifecycle. Старая `subscriptions` становится `subscription_tokens` с теми
же token hashes. Новая `users` заполняется группировкой по `telegram_id`, после
чего каждая subscription получает FK на account. Все downstream FK и колонки
переименовываются без удаления строк.

Billing переименовывает `core_user_id` в `core_subscription_id`. Отдельный
идемпотентный backfill хэширует token из уже сохранённого URL и сопоставляет его
с Core token hash. Совпадающие исторические Billing-строки могут ссылаться на
одну старую Core subscription; новые покупки всегда получают отдельную.

## Альтернативы

- Оставить отдельный Core user на каждую покупку.
- Хранить массив token hashes непосредственно в `users`.
- Пересоздать подписки и клиентов в новой схеме.

## Почему отклонены

Первый вариант дублирует account identity. Массив не позволяет независимо
управлять сроком, тарифом и assignments. Пересоздание нарушило бы требование
сохранить текущие ссылки и VPN credentials.

## Последствия

- Telegram account представлен одной строкой Core user.
- Покупки, остановка, expiry, retention и трафик изолированы по subscription.
- Действующие токены, URL и client identities сохраняются побитово.
- Legacy API aliases и поля node protocol удаляются только отдельной будущей
  миграцией после обновления всех потребителей.
