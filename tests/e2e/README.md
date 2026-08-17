# Local end-to-end tests

Набор связывает новый Core и Node Agent без сети и без реальных серверов.

- lifecycle: create → partial publication → retry → replay/restart → suspend →
  enable → delete;
- 2 000 users: 12 000 assignments после подключения cold node с тремя
  inbound instances;
- release metadata: immutable digest/channel/compatibility без secrets.

```bash
python3.12 -m venv .venv-e2e
.venv-e2e/bin/pip install -e './core/control-plane[dev]'
.venv-e2e/bin/pip install -e './nodes/node-agent[dev]'
.venv-e2e/bin/pytest tests/e2e --durations=10
```
