# BALAGAN nodes

- `vpn-agent` — сохранённый legacy inbound runtime adapter на Python 3.12.
- `ansible` — безопасная воспроизводимая конфигурация локальных inbound agents.
- `node-agent` — единый Python control-plane агент с WSS и SQLite journal.
- `ops` — локальный systemd healthcheck canary data/control plane.

Management API inbound agents слушают только loopback. Canary deployment
разрешён и выполнен; расширение fleet требует отдельного inventory и прохождения
оставшихся production gates.

`balagan-node-healthcheck.timer` проверяет systemd services, loopback API
XHTTP/gRPC/VLESS adapters, Xray config, data-plane listeners
`8443`/`9443`/`10443`, сайт на `443`, публичную TLS-панель 3x-ui на `2053`,
loopback-панель на `2054` и отсутствие встроенного subscription listener на
`2096`.
