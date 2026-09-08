# ADR 0012: Docker runtime для агентов VPN-ноды

**Статус:** Принято
**Дата:** Сентябрь 2026

## Контекст

Ansible устанавливал Node Agent и каждый legacy vpn-agent как Python wheel в
отдельный virtualenv и создавал systemd unit. В репозитории при этом уже были
Dockerfile обоих агентов. Два способа запуска усложняли обновление, rollback и
проверку фактической версии кода на ноде.

## Принятое решение

Ansible копирует build context обоих агентов на ноду, собирает локальные Docker
images и генерирует единый Compose-проект в `/opt/balagan/node`. Один контейнер
запускает Node Agent, отдельный контейнер создаётся для каждого включённого
inbound adapter. Контейнеры работают с UID/GID `10001`, используют host network
для доступа к loopback API x-ui и сохраняют только конфигурацию, identity и
journal через bind mounts.

Одноразовый enrollment выполняется внутри контейнера до запуска всего проекта.
Ротация mTLS выполняется самим Node Agent; после замены сертификата процесс
завершается и Compose перезапускает его. Старые systemd units и host virtualenv
удаляются после успешного запуска контейнеров. `x-ui` и Xray продолжают
управляться существующим systemd-сервисом.

## Альтернативы

- Оставить Python virtualenv и systemd units для всех агентов.
- Запустить x-ui вместе с агентами в Docker.
- Использовать bridge network и публиковать management API на host.

## Почему отклонены

Двойной runtime сохраняет расхождение между тестовым Compose и Ansible.
Контейнеризация x-ui меняет хранение его SQLite, управление Xray и проверенный
путь обновления. Bridge network не даёт контейнерам безопасно обращаться к
существующим loopback listeners без дополнительной публикации портов.

## Последствия

- На хосте постоянно работают systemd-сервисы x-ui, Docker и системные службы;
  Node Agent и vpn-agent видны через `docker compose ps`.
- Management API адаптеров остаются на `127.0.0.1:9101`–`:9104`.
- Обновление исходников требует повторного Ansible deploy и пересборки images.
- Healthcheck проверяет контейнеры Compose, loopback API и data-plane listeners.
