# Production readiness

> Результаты относятся к конкретной версии и условиям испытаний. Актуальные требования сверяйте по [состоянию окружения](current-state.md), [проверкам релиза](release-checklist.md) и [изоляции БД](database-role-isolation.md).

Этот список содержит проверки, которые нельзя считать выполненными только по
contract/unit tests.

## Результаты прежнего этапа

- [ ] `HAPP_IMPORT_NOT_VERIFIED`: в актуальной версии Happ проверить новые
  XHTTP direct/CDN URI с keepalive и переход Wi-Fi -> LTE -> Wi-Fi без ручного
  переподключения. Серверный Xray E2E всех четырёх профилей уже зелёный.
- [x] Реальная XHTTP CDN URI импортирована оператором в Happ и подключение
  подтверждено после production deployment.
- [x] Для XHTTP CDN опубликован edge DNS, подтверждены edge/origin TLS,
  `/api-test`, преобразование `OPTIONS -> POST` и полный Xray E2E через CDN.
- [ ] Закрыть XHTTP origin path от прямого обхода CDN и зафиксировать provider
  cache/WAF policy как production-конфигурацию.
- [x] Сверить фактическую сборку x-ui `v3.6.0` и схему Bearer-аутентификации с
  frozen legacy API contract.
- [x] Проверить типы и полный набор XHTTP padding/session/xmux fields на
  client-matched Xray `26.6.27`.
- [x] Провести canary и rollback rehearsal на отдельной тестовой ноде после
  явного разрешения оператора.
- [x] Проверить публичный DNS/TLS и отдельный gRPC inbound на `9443` с ALPN `h2`.
- [x] Заменить отказавший REALITY target `www.microsoft.com`, проверить
  `vkvideo.ru` через TLS 1.3/H2, isolated probe и live XHTTP/TCP traffic.
- [x] Мигрировать серверную Reality-цель с legacy `dest` на отображаемое 3x-ui
  поле `target` без смены private key, short ID, UUID и клиентов.
- [x] Проверить на live test adapter первую оплату, несколько повторных покупок,
  накопительное продление, provisioning retry и доставку уведомлений ботом.
- [x] Повторить полный live payment E2E до четырёх опубликованных URI и
  фактического Xray data-plane HTTP `204`; проверить replay идемпотентность.
- [ ] Настроить offsite backup, внешний alert channel и ротацию production
  secrets.
- [x] Выбрать ЮKassa, реализовать redirect checkout, provider idempotency,
  проверку webhook обратным GET payment и фоновый reconciliation.
- [ ] Указать `https://core.example/billing/webhooks/yookassa` в личном
  кабинете ЮKassa и провести одно контролируемое реальное списание/продление.
- [ ] Зафиксировать применимый сценарий чеков/54-ФЗ, оферту и процесс возврата.
- [ ] Перевыпустить ранее раскрытый Telegram token; test deployment Billing/Bot
  уже работает, а test payment adapter не должен запускаться в production.

Синтетические fixtures используют только `.example` domains и тестовые UUID.
Они по-прежнему имеют статус `HAPP_IMPORT_NOT_VERIFIED`: успешный production
gate относится к реальным URI canary-ноды, а не к обезличенным fixtures.
