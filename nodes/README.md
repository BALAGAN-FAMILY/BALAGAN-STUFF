# BALAGAN nodes

- `vpn-agent` — сохранённый legacy inbound runtime adapter на Python 3.12.
- `ansible` — безопасная воспроизводимая конфигурация локальных inbound agents.
- `node-agent` — целевой единый control-plane агент (этап 2).

Management API inbound agents слушают только loopback. Реальный deployment
запрещён без отдельного подтверждения оператора.
