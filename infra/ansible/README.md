# Public TLS automation

Playbook `playbooks/provision-public-certificate.yml` выпускает или сохраняет
существующий сертификат Let's Encrypt, включает `certbot.timer` и ставит
service-specific deploy hook.

Для Core используется challenge `webroot`: Nginx должен включать
`infra/nginx/acme-challenge.conf`. Для VPN node без HTTP-сервиса допустим
`standalone`, если порт `80/tcp` свободен.

Пример проверки и запуска:

```bash
ANSIBLE_CONFIG=infra/ansible/ansible.cfg \
  ansible-playbook --syntax-check \
  infra/ansible/playbooks/provision-public-certificate.yml

ANSIBLE_CONFIG=infra/ansible/ansible.cfg \
  ansible-playbook -i /path/to/private-inventory.ini \
  infra/ansible/playbooks/provision-public-certificate.yml \
  -e acme_domain=core.example \
  -e acme_challenge_mode=webroot \
  -e acme_reload_service=nginx \
  -e acme_email=operator@example.com
```

Production inventory и ACME account email не хранятся в Git. Если
`acme_email` пуст, Certbot регистрируется без email; это не мешает renewal, но
оператор не получит уведомления центра сертификации.

## Еженедельная проверка восстановления PostgreSQL

`playbooks/install-restore-drill.yml` устанавливает еженедельную проверку только
на существующем backup receiver subscription edge. Он не меняет Core, рабочий
PostgreSQL, публичные listener'ы, контейнеры выдачи или backup receiver. В
приватном inventory MSK1 должен входить в группу `subscription_edge`; для
одноразового inventory допустимо передать имя хоста через
`backup_restore_drill_target`. Также необходим digest неизменяемого образа
PostgreSQL:

```yaml
backup_restore_drill_postgres_image: postgres:16@sha256:replace-with-64-lowercase-hex-digest
```

Playbook отклонит изменяемый tag и хост без существующего receiver
`/var/backups/balagan-core`. Он скачивает выбранный образ и включает таймер на
воскресенье 04:30 по локальному времени; первый restore автоматически не
запускается. После проверки вывода playbook оператор может запустить первую
проверку:

```bash
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook \
  -i /path/to/private-inventory.ini \
  infra/ansible/playbooks/install-restore-drill.yml

ansible subscription_edge -i /path/to/private-inventory.ini -b \
  -m ansible.builtin.systemd -a 'name=balagan-restore-drill.service state=started'
```

Отчёт не содержит данных подписок и доступен только root по пути
`/var/lib/balagan-ops/restore-drill/last-success.json`.
