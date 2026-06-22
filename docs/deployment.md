# Deployment

## Модель deployment для Phase 1

Phase 1 использует container-based deployment с отдельными контейнерами для:

- Core API
- Subscriptions API
- Telegram Bot
- Provisioner
- PostgreSQL
- Redis
- Nginx

Этот документ описывает только правила deployment. Реализация Docker Compose и production infrastructure пока не выполняется.

## Правила переносимости

- Все service URLs должны задаваться через environment variables.
- Нельзя хардкодить IP-адреса.
- Нельзя хардкодить production domains.
- Нельзя зависеть от host-specific absolute paths.
- Система должна переноситься на другой сервер за счет конфигурации, а не переписывания кода.

## Роли серверов

Структура репозитория заранее предусматривает отдельные deployment-направления:

- `deploy/core-server/`
- `deploy/node-server/`

Пока это только placeholder-каталоги для будущих deployment assets.

## Правила конфигурации

Конфигурация должна поступать из environment variables или deployment-managed secrets.

Примеры:

- internal service URLs
- public base URL
- database connection strings
- Redis connection strings
- payment credentials
- bot credentials
- VPN node integration credentials

## Сетевые правила

- Публичная точка входа ожидается через Nginx.
- Внутренний трафик сервисов остается во внутренней container network.
- VPN-трафик идет напрямую между клиентскими приложениями и VPN-нодами.
- VPN-трафик не должен проходить через Core API, Subscriptions API или Telegram Bot.

## Отложенные элементы

На этом этапе не реализуются:

- service definitions в `docker-compose.dev.yml`
- production compose files
- reverse proxy configuration
- TLS automation
- backup automation
