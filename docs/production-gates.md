# Production gates после canary-развёртывания этапа 4

> Исторический документ. Для работы с актуальной версией сверяйтесь с [состоянием системы](current-state.md), [архитектурой](architecture.md) и [диагностикой](operations.md).

Документ фиксирует состояние canary на 20 августа 2026 года.
Адреса серверов, учётные данные, ключи и токены в репозитории не хранятся.

## Что проверено на реальной инфраструктуре

- Core и PostgreSQL 16 развёрнуты на отдельном Core host. FastAPI слушает только
  loopback, внешний HTTPS обслуживает Nginx.
- Node Agent зарегистрирован одноразовым enrollment token, установил исходящее
  WSS-соединение с клиентским сертификатом и передал capability report.
- На canary node установлен 3x-ui `v3.6.0` из pinned AMD64 artifact с SHA-256
  `3c6b72f216ca6acc6c0b99b1f90b629579a483824b6cf744b23aeba28ebf3bd3`.
  Удалённый `master/install.sh` не выполнялся.
- Проверены Bearer-аутентификация и global client API 3x-ui `v3.6.0`. Legacy
  adapter использует совместимый fallback для create/update/delete клиента.
- XHTTP direct + REALITY inbound проходит встроенную проверку конфигурации Xray
  и слушает публичный data-plane порт `8443/tcp`.
- gRPC + TLS inbound слушает отдельный публичный `9443/tcp`. TLS-проверка
  подтверждает SAN ноды, доверенную цепочку Let's Encrypt и ALPN `h2`.
- VLESS TCP + REALITY Vision inbound слушает отдельный публичный
  `10443/tcp`.
- `443/tcp` зарезервирован за сайтом-заглушкой, публичная TLS-панель 3x-ui
  доступна на `2053/tcp`, а сам x-ui слушает только `127.0.0.1:2054`.
- Core и node доступны по выделенным DNS-именам. Публичные сертификаты выпущены
  Certbot и автоматически продлеваются через systemd timer; node-control mTLS
  сохранён поверх публичного Core TLS.
- 3x-ui panel и vpn-agent слушают только loopback. Встроенный subscription
  server 3x-ui отключён; подписками владеет Core.
- Выполнен полный lifecycle через реальный control path и fanout на четыре
  inbound: create -> subscription -> suspend -> enable с тем же UUID/config ->
  delete -> `410 Gone`.
- После проверки удалены synthetic client и активные assignments. Node остаётся
  подключённой, inbound имеет состояние `ready`.
- На Core включён ежедневный PostgreSQL custom-format backup с SHA-256,
  14-дневным retention и проверкой `pg_restore --list`. Первый архив успешно
  восстановлен во временную отдельную БД, схема и Alembic revision проверены.
- На реальной canary node выполнена преднамеренная rollback rehearsal: после
  неуспешного candidate health check Ansible восстановил pinned
  last-known-good vpn-agent, проверил service и HTTP health и остановил rollout.
- На Core и canary node включены пятиминутные systemd health timers. Они
  проверяют процессы, loopback API, PostgreSQL/backup freshness, Xray config и
  отсутствие неожиданного subscription listener 3x-ui. Первые запуски успешны.
- XHTTP CDN развёрнут отдельным inbound и adapter, опубликован через edge path
  `/api-test`; серверный Xray E2E и подключение в Happ подтверждены.
- Серверная Reality-цель хранится в актуальном `realitySettings.target` и видна
  в 3x-ui; миграция с `dest` сохранила ключи, short ID, UUID и клиентов.
- Live test payment прошёл весь путь до четырёх опубликованных URI и Xray
  data-plane HTTP `204`; повторная доставка того же платежа срок не меняет.
- Xray закреплён отдельно от 3x-ui на версии `26.6.27`, совпадающей с хорошо
  поддерживаемым клиентским core Happ. XHTTP direct/CDN используют `packet-up`,
  15-секундный H2 keepalive и ограниченное переиспользование соединений. После
  bulk refresh семь активных пользователей имеют 28 актуальных конфигов.

## Блокирующие проверки перед production

- XHTTP CDN включён; остаётся закрыть origin path от прямого обхода CDN и
  зафиксировать provider cache/WAF policy.
- Секреты пока находятся в root/group-protected файлах на серверах. Перед
  расширением fleet нужен Ansible Vault либо внешний secret store и регламент
  ротации.
- Локальный backup/restore и health timers проверены, но до production нужны
  offsite-копирование, внешний канал доставки timer failure alerts и регламент
  периодической restore-репетиции.
  Replica/PITR остаются запланированным post-MVP улучшением согласно baseline.
- REALITY target `vkvideo.ru` проверен на TLS 1.3, ALPN `h2`, изолированном
  REALITY-контуре и обоих live-inbound. Перед расширением fleet остаётся
  observation window; Ansible блокирует rollout цели без TLS 1.3/H2.
- Canary-подписки публикуют `fp=firefox` для XHTTP и gRPC, а TCP использует
  `fp=qq`. На TCP `10443/tcp` сохранён `flow=xtls-rprx-vision`; VPN
  по-прежнему не использует `443/tcp`. Повторный импорт и подключение
  актуальным Happ после смены fingerprint ещё не подтверждены оператором.
- Нужны реальный Wi-Fi/LTE handoff test, observation window и только затем
  последовательное расширение fleet
  (`serial: 1`, `max_fail_percentage: 0`). Реальный rollback playbook уже
  проверен на canary.

## Следующая разрешённая последовательность

1. Добавить offsite backup, внешний alert channel, secret rotation и
   observation window.
2. После observation window расширять fleet по одной ноде.
3. Закрыть прямой обход CDN origin и повторить проверку после изменения policy.

Telegram-бот и независимый test Billing уже развёрнуты; реальные платежи
остаются выключенными до выбора провайдера и прохождения payment gates.
Подробный срез и команды read-only проверки находятся в `current-state.md`.
