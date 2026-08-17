# Node Ansible

Роль разворачивает несколько экземпляров legacy `vpn-agent` на уникальных
loopback ports и создаёт descriptors для единого Node Agent.

Безопасные свойства:

- SSH host key checking включён;
- artifact digest проверяется на controller до передачи;
- management API слушают только `127.0.0.1`;
- секрет находится в Ansible Vault и не записывается в обычные vars;
- rollout использует `serial: 1`, `max_fail_percentage: 0`;
- playbook не создаёт inbound в x-ui и не исполняет remote shell из Core.

Пример gRPC объявляет отдельный публичный listener `9443/tcp`. XHTTP direct
остаётся на `443/tcp`; оба транспорта используют одно DNS-имя ноды, поскольку
порт является частью endpoint, а не DNS.

Из архива `vpn-ansible (1).zip` добавлена отдельная роль `xhttp_proxy` для
CDN/XHTTP reverse proxy. Она принимает только loopback upstreams, не содержит
production inventory и требует заранее выпущенный TLS-сертификат.

`node_agent` устанавливает pinned wheel, создаёт непривилегированную identity,
передаёт one-time enrollment token с mode `0600` и запускает enrollment только
при отсутствии `node-id`. Локальный token inbound adapters доступен обоим
процессам через отдельную read-only группу `balagan-node`.

`python_component_update` проверяет digest нового и last-known-good wheel,
сохраняет конфигурацию, обновляет один компонент, проверяет health и в `rescue`
восстанавливает wheel/config. Rollout playbooks всегда используют `serial: 1`.

Для преднамеренной canary rollback rehearsal сервис может указать неуспешный
`health_url` кандидата и отдельный рабочий `rollback_health_url`. Параметры
`health_retries` и `health_delay_seconds` ограничивают время такой проверки;
обычный production release использует безопасные значения по умолчанию.

Подготовка без deployment:

```bash
python3.12 -m build nodes/vpn-agent
shasum -a 256 nodes/vpn-agent/dist/vpn_agent-*.whl
python3.12 -m pip install -r nodes/ansible/requirements-dev.txt
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook --syntax-check nodes/ansible/playbooks/deploy-vpn-agents.yml
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook --syntax-check nodes/ansible/playbooks/configure-xhttp-proxy.yml
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook --syntax-check nodes/ansible/playbooks/deploy-node-agent.yml
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook --syntax-check nodes/ansible/playbooks/update-node-components.yml
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook -i localhost, nodes/ansible/playbooks/rehearse-node-update.yml
```

Перед реальным запуском нужны отдельное подтверждение, реальный inventory,
Vault secret и проверенный wheel digest.
