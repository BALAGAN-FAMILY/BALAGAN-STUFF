# BALAGAN Node Agent

[Порядок команд и повторов](../../docs/provisioner.md) · [Проверка профилей](../../docs/vpn.md) · [Выдача с реплики](../../docs/subscription.md)

Для роли `subscription-edge` проверяйте свежесть локальной реплики и HTTP-ответ по тестовой ссылке.
При замене сервера отдельно проверяйте временную идентичность кандидата и исключение её из боевых назначений.
[Ротация](../../docs/node-rotation.md)

Один Python 3.12 процесс на VPN-ноде:

- локально создаёт private key/CSR и выполняет one-time enrollment;
- ежедневно проверяет срок mTLS-сертификата и автоматически обновляет его через
  защищённый текущим сертификатом Core endpoint за семь дней до истечения;
- держит одно исходящее mTLS WSS-соединение с Core;
- ACK-ает команды только после durable SQLite commit;
- дедуплицирует `command_id` и применяет `user_generation` fencing;
- сохраняет случайный VLESS UUID клиента для каждого поколения пользователя и
  передаёт один и тот же UUID всем локальным inbound-адаптерам;
- обнаруживает inbound descriptors и вызывает generic
  `legacy_vpn_agent_v0` adapter по loopback HTTP;
- отправляет capability, heartbeat и per-inbound command results.

Node Agent не выполняет shell-команды, не управляет Xray напрямую и не имеет
protocol-specific ветвей.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e './nodes/node-agent[dev]'
.venv/bin/pytest nodes/node-agent/tests
```
