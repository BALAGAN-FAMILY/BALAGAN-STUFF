# Core deployment

The Core playbook targets a clean Ubuntu 22.04+ VPS. It installs Docker Engine and Compose, creates the `balaganshik` service account, configures UFW, creates a private Core CA, obtains the public Let's Encrypt certificate, configures Nginx for HTTPS/WSS and starts the PostgreSQL/Core/Billing/Bot stack.

The PostgreSQL role inside the database remains `postgres`. Its password is supplied through Ansible Vault and rendered only into a remote `.env` file with mode `0600`. Containers run as `balaganshik`; the database volume is not exposed publicly.

## Preparation

```bash
ansible-galaxy collection install -r infra/ansible/requirements.yml
cp infra/ansible/inventory/hosts.ini /private/balagan/core-hosts.ini
cp infra/ansible/inventory/core-vars.yml.example /private/balagan/core-vars.yml
ansible-vault encrypt /private/balagan/core-vars.yml
```

The inventory must contain a `core` host and a verified SSH host key. Set `core_domain`, `core_public_url`, repository version and all secret variables in the private vars file.

## Dry checks

```bash
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook --syntax-check \
  -i /private/balagan/core-hosts.ini \
  infra/ansible/playbooks/deploy-core.yml \
  --ask-vault-pass
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook --check --diff \
  -i /private/balagan/core-hosts.ini \
  infra/ansible/playbooks/deploy-core.yml \
  --ask-vault-pass
```

## Deployment

Run only after verifying DNS for the Core domain and the SSH host key:

```bash
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook \
  -i /private/balagan/core-hosts.ini \
  infra/ansible/playbooks/deploy-core.yml \
  --ask-vault-pass
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook \
  -i /private/balagan/core-hosts.ini \
  infra/ansible/playbooks/core-backup.yml \
  --ask-vault-pass
```

The playbook does not create users or subscriptions. After deployment, create a Core enrollment token through the authenticated admin API and pass that one-time token to the node playbook. The node protocol uses numeric Core IDs while mTLS transport keeps the node ID in the certificate CN and `X-Balagan-Node-Id` header.

Log retention is intentionally not configured here until the retention policy is agreed.
