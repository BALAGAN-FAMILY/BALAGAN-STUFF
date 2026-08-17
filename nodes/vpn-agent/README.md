# Legacy vpn-agent v0

Сохранённый Python 3.12 inbound runtime adapter. Один процесс управляет одним
inbound x-ui и предоставляет frozen loopback HTTP API, описанный в
`contracts/legacy-v0.json`.

Node Agent использует один generic adapter `legacy_vpn_agent_v0`; Core и Node
Agent не знают XHTTP/CDN/gRPC parameters. Legacy heartbeat направляется в
локальный compatibility endpoint Node Agent и не является источником состояния.

Локальные тесты:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e './nodes/vpn-agent[dev]'
.venv/bin/pytest nodes/vpn-agent/tests nodes/ansible/tests
```

Фактический импорт generated URI в Happ остаётся
`HAPP_IMPORT_NOT_VERIFIED` до production readiness проверки.
