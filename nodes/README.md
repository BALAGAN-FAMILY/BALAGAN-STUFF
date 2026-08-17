# BALAGAN nodes

- `vpn-agent` — сохранённый legacy inbound runtime adapter на Python 3.12.
- `ansible` — безопасная воспроизводимая конфигурация локальных inbound agents.
- `node-agent` — единый Python control-plane агент с WSS и SQLite journal.

Management API inbound agents слушают только loopback. Реальный deployment
запрещён без отдельного подтверждения оператора.
