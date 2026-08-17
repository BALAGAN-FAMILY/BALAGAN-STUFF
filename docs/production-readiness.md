# Production readiness

Этот список содержит проверки, которые нельзя считать выполненными только по
contract/unit tests.

## Обязательные блокеры

- [ ] `HAPP_IMPORT_NOT_VERIFIED`: импортировать эталонные XHTTP direct, XHTTP
  CDN и gRPC URI в поддерживаемую production-версию Happ.
- [x] Сверить фактическую сборку x-ui `v3.6.0` и схему Bearer-аутентификации с
  frozen legacy API contract.
- [x] Проверить типы и полный набор XHTTP padding/session fields на Xray
  `26.7.28`.
- [x] Провести canary и rollback rehearsal на отдельной тестовой ноде после
  явного разрешения оператора.
- [x] Проверить публичный DNS/TLS и отдельный gRPC inbound на `9443` с ALPN `h2`.
- [ ] Настроить offsite backup, внешний alert channel и ротацию production
  secrets.

Синтетические fixtures используют только `.example` domains и тестовые UUID.
Они проверяют форму URI и encoding, но не доказывают совместимость с Happ.
