# GitHub Actions для BALAGAN

Решение описано в [ADR 0020](adr/0020-github-actions-ci-release.md). Workflows
живут в репозитории `Tim2la/BALAGAN-STUFF`; другое имя Git-remote на локальном
компьютере не меняет целевой репозиторий GitHub Actions.

## CI

`ci.yml` запускается для PR в `main`, push в `main` и как проверка перед
публикацией образов. Он выполняет:

1. Тесты текущих Python-пакетов и архивных компонентов. Архивный Backend
   получает изолированный PostgreSQL 16 и проверяется как обязательный job.
   `contracts` запускается отдельно как наблюдательный job: на текущем `main`
   пять его тестов уже падают из-за расхождения UUID/числовых ID в фикстурах
   и схемах, а также отсутствующих URI в двух синтетических фикстурах.
   Это явно видно в Actions, но не блокирует выпуск текущего runtime.
2. Core–Node E2E и тесты Ansible-шаблонов, не требующие реальных серверов.
3. Сборку Docker-образов Core, Billing, Telegram Bot, Node Agent, VPN Agent и
   PostgreSQL без отправки в registry.

Задания не получают production-секретов. Проверки Ansible используют тестовые
шаблоны, а не приватный inventory или Vault.

## Ручная публикация в GHCR

Оператор открывает Actions → `Publish images` → Run workflow и выбирает ветку
`main`. Workflow откажется публиковать при запуске с другой ветки. Сначала
полностью выполняется тот же CI, затем образы отправляются в GHCR с тегом
`sha-<полный SHA>`. В выводе задания сохраняются имена образов и их digests.

Нужны разрешённые GitHub Actions и право публикации packages для репозитория.
Workflow использует `GITHUB_TOKEN`; персональный токен и SSH-доступ к серверам
не нужны. Если организация ограничивает Actions, нужно разрешить две
закреплённые версии `actions/checkout` и `actions/setup-python`.

Выпуск **не меняет работающие серверы**. Для production позже понадобится
отдельный CD с pinned digest, согласованными backup обеих баз, миграционным
gate, health/smoke, последовательным обновлением нод и проверенным rollback.
Существующие Ansible playbook’и остаются основой этого этапа; отключённые
ноды не должны попадать в rollout.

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
