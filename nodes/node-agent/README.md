# BALAGAN Node Agent

Один Python 3.12 процесс на VPN-ноде:

- локально создаёт private key/CSR и выполняет one-time enrollment;
- держит одно исходящее mTLS WSS-соединение с Core;
- ACK-ает команды только после durable SQLite commit;
- дедуплицирует `command_id` и применяет `user_generation` fencing;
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
