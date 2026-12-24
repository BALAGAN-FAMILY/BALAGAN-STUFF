# Core deployment

The Core playbook targets a clean Ubuntu 22.04+ VPS. It installs Docker Engine and Compose, creates the `balaganshik` service account, configures UFW, creates a private Core CA, obtains the public Let's Encrypt certificate, configures Nginx for HTTPS/WSS and starts the PostgreSQL/Core/Billing/Bot stack.

`playbooks/deploy-core.yml` is a **bootstrap** procedure for a clean host. Do
not apply it to the current production Core: it has a historical cutover layout
and Docker Compose project named `balagan-live`. For a release of that existing
stack, first run the separate read-only preflight below.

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

## Existing production Core: release preflight

The preflight validates only a staged, digest-pinned release bundle. It never
pulls an image, changes a database, runs a migration or restarts a container.

```bash
cp infra/ansible/inventory/core-release-vars.yml.example \
  /private/balagan/core-release-vars.yml
ansible-vault encrypt /private/balagan/core-release-vars.yml

ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook \
  -i /private/balagan/core-hosts.ini \
  infra/ansible/playbooks/preflight-core-release.yml \
  -e @/private/balagan/core-release-vars.yml \
  --ask-vault-pass
```

## Existing production Core: GHCR application release

`playbooks/deploy-core-release.yml` updates Core, Billing, Telegram Bot, Family Bot
and the existing rotation worker from one immutable manifest. It retains the
PostgreSQL and Nginx images and restarts Nginx to refresh the Core address.
The operator schedules deployment independently of VPS replacement. The role
does not wait for active rotations or run migrations. Keep both Compose files
from the previous release and their referenced private configuration available.
See [the worker rollout prerequisites](../node-rotation-worker/README.md#обновление-из-ghcr).

Create and encrypt a private vars file from
`inventory/core-registry-release-vars.yml.example`. The GHCR credential needs
only `read:packages`; the playbook logs out after pulling the selected images.

```bash
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook --syntax-check \
  -i /private/balagan/core-hosts.ini \
  infra/ansible/playbooks/deploy-core-release.yml

ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook \
  -i /private/balagan/core-hosts.ini \
  infra/ansible/playbooks/deploy-core-release.yml \
  -e @/private/balagan/core-registry-release-vars.yml \
  --ask-vault-pass
```

For a database migration, PostgreSQL change, Nginx/configuration change or a
release whose compatibility is uncertain, stop and prepare a separate approved
runbook. See ADR 0030.
