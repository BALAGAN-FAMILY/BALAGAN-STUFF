# ADR 0036: Обязательная проверка кандидата через действующий Core

**Статус:** Принято
**Дата:** Декабрь 2026

## Контекст

Доставка тестовой ссылки ботом не доказывает связь Node Agent новой VPS с Core.
Пользователь подтвердил проверку именно действующего Core до выдачи ссылки.

## Принятое решение

У временной ноды и одноразового enrollment token хранится rotation_id.
Это отдельная identity, которая исключена из fanout, reconcile, подписок,
Billing readiness и выбора subscription replica независимо от pool/connected.
Привязка к операции задаётся только worker, обычный enrollment API её не принимает.

Worker перед арендой проверяет HTTPS URL действующего Core и публичный CA-файл.
Затем создаёт привязанный к операции enrollment token. Его исходное значение
хранится только в приватном state volume. Candidate регистрируется в Core,
открывает mTLS WSS и сообщает capabilities двух тестовых self-steal адаптеров.
Core через обычный transactional outbox отправляет node.probe с уникальным nonce.
Node Agent сохраняет команду и результат в SQLite journal, возвращая nonce,
capability hash и список инбаундов без обращения к клиентам или изменения Xray.
Worker проверяет identity, свежесть соединения, capabilities и успешный результат.

Ссылка доступна в боте только после Core OK и двух HTTPS-проверок через Helsinki.
Каждый повтор worker перепроверяет Core; старого файла с флагом OK недостаточно.
При отмене, отказе и завершении переноса удаляются только временная регистрация,
её credentials, отчёты, команды и enrollment token. Production identity не меняется.
Активный WSS проверяет существование/статус ноды перед обработкой каждого сообщения.

## Альтернативы

Отдельный тестовый Core, websocket ping и доступность Telegram не доказывают
работу enrollment, сертификатов, outbox и результата в production control plane.

## Последствия

Нужны согласованные версии Core, Node Agent и worker. Без Core тестовая ссылка
не выдаётся. Изменения runtime требуют отдельного deployment; тесты выполняются
в изолированном окружении, без рассылки настоящим клиентам.

Защита от смешанных версий: до аренды worker проверяет HTTPS
`GET /control/v1/features` и feature `rotation_test_identity.v1`. Candidate
использует отдельную CLI-команду `enroll-rotation-test` и endpoint
`POST /control/v1/rotation/enroll`; старые Core/агент отвергают этот путь.
Обычный enrollment не принимает token с rotation_id, тестовый — обычный token.
