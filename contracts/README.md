# BALAGAN executable contracts

Этот каталог фиксирует результаты этапа 0 приоритетного MVP baseline.

- `control/v1/openapi.yaml` — enrollment, certificate rotation, snapshot и WSS
  handshake endpoint.
- `control/v1/*.schema.json` — расширяемые stream envelopes и известные v1
  message/command types.
- `node-agent/v1/inbound-descriptor.schema.json` — descriptor legacy loopback
  adapter и будущей UDS boundary.
- `fixtures/control` — v1.0/v1.1 compatibility и replay fixtures.
- В stream envelope, командах и replay oracle идентификаторы нод, команд и
  пользователей представлены положительными целыми числами; `message_id`
  остаётся UUID. Это совпадает с текущим Core–Node runtime.
- `fixtures/client-configs` — синтетические Happ URI golden fixtures.

Все client-config fixtures имеют статус `HAPP_IMPORT_NOT_VERIFIED`. Их нельзя
считать доказательством фактического импорта в Happ.

Запуск тестов:

```bash
python3.12 -m venv .venv-contracts
.venv-contracts/bin/pip install -e './contracts[test]'
.venv-contracts/bin/pytest contracts/tests
```

Контрактные правила:

1. ACK отправляется только после durable write локального command journal.
2. Одинаковый `command_id` с тем же effect payload выполняется один раз; другой
   payload с тем же ID является integrity error.
3. Unknown optional fields не ломают совместимость minor-версий.
4. Unknown message/command type не маршрутизируется на fallback operation.
5. Core и Node Agent не анализируют protocol-specific URI/config поля.
