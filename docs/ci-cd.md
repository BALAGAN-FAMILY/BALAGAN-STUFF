# GitHub Actions для BALAGAN

Решение описано в [ADR 0020](adr/0020-github-actions-ci-release.md). Workflows
живут в репозитории `Tim2la/BALAGAN-STUFF`; другое имя Git-remote на локальном
компьютере не меняет целевой репозиторий GitHub Actions.

## CI

`ci.yml` запускается для PR в `main` и как обязательная проверка перед
публикацией образов. Он выполняет:

1. Тесты текущих Python-пакетов и архивных компонентов. Архивный Backend
   получает изолированный PostgreSQL 16. Пакет `contracts` — обязательная
   проверка: фикстуры используют числовые ID как текущий Core–Node protocol,
   а синтетические URI включают VLESS, Trojan и Hysteria2.
2. Core–Node E2E и тесты Ansible-шаблонов, не требующие реальных серверов.
3. Сборку Docker-образов Core, Billing, Telegram Bot, Node Agent, VPN Agent и
   PostgreSQL без отправки в registry.

Задания не получают production-секретов. Проверки Ansible используют тестовые
шаблоны, а не приватный inventory или Vault.

## Публикация в GHCR после push в main

Каждый push в `main` запускает `Publish images`. Workflow полностью выполняет
тот же CI, затем отправляет образы в GHCR с тегами `sha-<полный SHA>` и `main`.
После этого он публикует OCI-образ `balagan-core-release-manifest`: в нём лежит
JSON со всеми точными ссылками `repository@sha256:...` для этого коммита.

Для production используется только manifest и его digest. Тег `main` удобен
для просмотра, но не используется при деплое.

Нужны разрешённые GitHub Actions и право публикации packages для репозитория.
Workflow использует `GITHUB_TOKEN`; персональный токен и SSH-доступ к серверам
не нужны. Если организация ограничивает Actions, нужно разрешить две
закреплённые версии `actions/checkout` и `actions/setup-python`.

Выпуск **не меняет работающие серверы**. Перед production rollout оператор
извлекает manifest из GHCR, подставляет его digest-пиннинги в release bundle и
запускает `preflight-core-release.yml`. Затем отдельный подтверждённый rollout
выполняет backup, миграционный gate, health/smoke, последовательное обновление
и проверенный rollback. Отключённые ноды не должны попадать в rollout.

## Локальная проверка

Тесты каждого пакета запускаются из корня репозитория после установки его
dev-зависимостей, например:

```bash
python3.12 -m pip install -e './core/control-plane[dev]'
python3.12 -m pytest core/control-plane/tests
```

Для связанного набора дополнительно установите Node Agent, VPN Agent,
`nodes/ansible/requirements-dev.txt` и выполните:

```bash
python3.12 -m pytest tests/e2e nodes/ansible/tests
```
