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
