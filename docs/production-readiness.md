# Production readiness

Этот список содержит проверки, которые нельзя считать выполненными только по
contract/unit tests.

## Обязательные блокеры

- [ ] `HAPP_IMPORT_NOT_VERIFIED`: импортировать эталонные XHTTP direct, XHTTP
  CDN и gRPC URI в поддерживаемую production-версию Happ.
- [ ] Сверить фактическую сборку x-ui и схему аутентификации с frozen legacy API
  contract.
- [ ] Проверить типы и полный набор XHTTP padding/session fields на выбранной
  версии Xray.
- [ ] Провести canary и rollback rehearsal на отдельной тестовой ноде только
  после явного разрешения оператора.

Синтетические fixtures используют только `.example` domains и тестовые UUID.
Они проверяют форму URI и encoding, но не доказывают совместимость с Happ.
