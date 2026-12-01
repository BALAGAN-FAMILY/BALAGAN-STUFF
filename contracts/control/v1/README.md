# Core–Node control v1 semantics

## Transport

- Node Agent инициирует одно mTLS WSS-соединение `/control/v1/stream`.
- HTTPS используется для enrollment, certificate rotation и immutable full
  snapshot. WSS не является durable storage.
- PostgreSQL `commands` + transactional outbox — durable источник Core;
  SQLite journal — durable execution record ноды.

## Доставка и ACK

Команда проходит состояния:

```text
queued -> delivered -> accepted -> running -> succeeded
                                    |
                                    +-> retrying -> running
                                    +-> failed
queued/delivered/accepted/retrying -> expired
```

`accepted` разрешён только после fsync/durable commit локальной команды. Один
`command_id` может доставляться повторно. Повтор с эквивалентным effect payload
возвращает сохранённый ACK/result без side effect; другой payload с тем же ID —
integrity error. `message_id` дедуплицирует transport, но не effect.

Канонические mutating commands: `user.upsert`, `user.disable`, `user.enable`,
`user.delete`. Для каждой обязателен `user_generation`; более старое поколение
не может включить или создать окончательно удалённого пользователя.

## Частичный результат и retries

Result содержит per-inbound `effects`. Если часть inbound instances применена,
эти результаты не откатываются и их client configs можно публиковать сразу.
При transient error общий command status — `retrying`; повтор адресуется только
неуспешным targets. `applied_revision` всей ноды продвигается только после
readback всех обязательных targets.

Ориентир backoff с jitter: 5 s, 15 s, 1 min, 5 min, 30 min, затем раз в час.
Core дополнительно сканирует `pending/retrying/failed` и старые `running`
назначения каждые 6 часов. Permanent errors не повторяются автоматически без
изменения desired state или operator action.

## Совместимость

- v1 принимает неизвестные optional fields.
- Unknown message/command type возвращает `UNSUPPORTED_MESSAGE_TYPE` или
  `UNSUPPORTED_CAPABILITY` и никогда не вызывает fallback action.
- Minor version выбирается как максимальная общая в major v1.
- Client configs являются opaque sensitive strings; их нельзя включать в logs,
  metrics labels или generic error details.

## Телеметрия трафика

Node Agent периодически отправляет `traffic_report` с абсолютными `up/down`
для каждой пары user/inbound. `counter_epoch` постоянен в рамках локального
журнала, а `sequence` монотонно растёт внутри epoch. Core принимает один отчёт
идемпотентно, вычисляет разницу с предыдущим значением и сохраняет накопительный
итог; новый epoch позволяет безопасно пережить переустановку Node Agent.

## Read-only node.probe.v1

Агент объявляет `node.probe.v1` в node_capabilities. Core посылает команду
`node.probe` с command_id, issued_at, deadline, desired_revision и nonce
(64 шестнадцатеричных символа), без user_id и user_generation. Ответ — обычный
command_result с probe: nonce, capability_hash, inbound_instance_ids.
Команда проходит durable journal/outbox и result_ack; она не создаёт клиентов,
не обращается к VPN adapters и не меняет applied_revision. Применение к старым
агентам без этой capability не допускается.

Защита от смешанных версий: до аренды worker проверяет HTTPS
`GET /control/v1/features` и feature `rotation_test_identity.v1`. Candidate
использует отдельную CLI-команду `enroll-rotation-test` и endpoint
`POST /control/v1/rotation/enroll`; старые Core/агент отвергают этот путь.
Обычный enrollment не принимает token с rotation_id, тестовый — обычный token.
