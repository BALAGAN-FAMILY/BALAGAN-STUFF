# Развитие BALAGAN

## Что реализовано в основной ветке

| Направление | Действующее решение | Где проверить |
|---|---|---|
| Управление доступом | Core, транзакционная очередь, WSS, журнал Node Agent, защита от запоздавших результатов | [Архитектура](architecture.md) |
| Подписки | Несколько покупок на клиента, отдельный токен, обновление и реплика выдачи | [Подписки](subscription.md) |
| Коммерция | ЮKassa, продления, промокоды, партнёры и финансовые отчёты | [Сценарии бота](commerce-and-telegram.md) |
| Семейный доступ | Проверка владельца и отдельные полномочия для ротации | [Family](../core/family-bot/README.md) |
| Управление нодами | Terraform и Ansible, тестовый кандидат, подтверждение, переключение и отложенный вывод источника | [Ротация](node-rotation.md) |
| Устойчивость | Раздельные роли PostgreSQL, проверка восстановления, мониторинг и очистка истории команд репликации | [Эксплуатация](operations.md) |
| Разработка | PR в main, Codex Review Gate, GitHub Actions, выпуск образов в GHCR | [CI](ci-cd.md) |

## Что требует проверки перед следующим выпуском

- Согласовать ключи образов release manifest и проверки Ansible. Критерий готовности — опубликованный комплект проходит проверку роли на изолированном стенде. [Ограничение релиза](deployment.md#выпуск-из-ghcr)
- Проверить установку на чистом хосте с актуальными версиями обеих схем, отдельными ролями и восстановлением копий. [Критерии приёмки](release-checklist.md)
- Для публичного PR подтвердить блокировку слияния при открытых замечаниях и повторный запуск проверки после исправления. [Диагностика ревью](ci-cd.md#обязательное-ревью-codex)

## Первоначальный план MVP

Старый план фиксирует порядок разработки первой версии. Фактические сервисы
и версии сверяются по [срезу окружения](current-state.md).

Дата начала: Июль 2026.  
Дедлайн MVP: 10 Июля 2026.

---

## Этапы реализации

### Этап 0: Инфраструктура (ЗАВЕРШЕНО)

- [x] Core Server настроен (Ubuntu 24.04 + Docker + PostgreSQL 16)
- [x] Безопасность: UFW, Fail2Ban, SSH-ключи
- [x] Репозиторий BALAGAN-STUFF структурирован
- [x] Документация и ADR созданы

### Этап 1: Backend (ЗАВЕРШЕНО)

- [x] SQLAlchemy 2.x модели (backend/app/db/models.py)
- [x] Alembic: первая миграция (все 10 таблиц)
- [x] Применить миграцию локально через Docker Compose
- [x] Repositories (user, subscription, payment, vpn_client, vpn_node, provisioning)
- [x] Services (user, plan, subscription, payment, token, provisioning)
- [x] API v1 эндпоинты (users, plans, subscriptions, payments, tokens)
- [x] Internal API (provisioner jobs, sub_hub bundle)
- [x] Robokassa webhook
- [x] Dockerfile для Backend
- [x] docker-compose.yml (postgres + backend + остальные сервисы)
- [x] Тесты Repository Layer + Service Layer + API Layer
- [x] Развёрнут на Foreign Core из GitHub-репозитория

### Этап 2: Provisioner (ЗАВЕРШЕНО)

- [x] Xray Client (auth, CRUD, UUID-ротация)
- [x] Worker (polling jobs, execute, report)
- [x] Reconciler (30-минутная сверка)
- [x] Retry с backoff
- [x] Dockerfile
- [x] Добавить в docker-compose.yml
- [x] Развёрнут на Foreign Core и проверен через официальный API 3x-ui

### Этап 3: Telegram Bot (ЗАВЕРШЕНО)

- [x] /start — регистрация
- [x] Главное меню и статус подписки + subscription-ссылка
- [x] Выбор тарифа + Robokassa URL
- [x] Инструкции, поддержка, FAQ
- [x] Уведомления об истечении подписки
- [x] Admin-команды (/stats, /grant, /ban, /unban, /checksub, /getlink)
- [x] Dockerfile
- [x] Добавить в docker-compose.yml
- [x] Развёрнут на Foreign Core; регистрация пользователя через Backend проверена

### Этап 4: Subscription Hub (ЗАВЕРШЕНО)

- [x] GET /sub/{token} → VLESS URI bundle
- [x] GET /sub/{token}/qr
- [x] Заголовки: profile-title, subscription-userinfo
- [x] Dockerfile
- [x] Добавить в docker-compose.yml
- [x] Развёрнут на Foreign Core; выдача VLESS bundle проверена

### Этап 5: Первая VPN-нода (ЗАВЕРШЕНО)

- [x] Подготовить VPS первой ноды (Ubuntu update, UFW, Fail2Ban, nginx, certbot)
- [x] Установить 3x-ui + Xray на VPS первой ноды
- [x] Создать VLESS TCP Reality inbound
- [x] Включить Xray access.log для limitIp
- [x] Выпустить TLS для `panel.nl1.balaganet.ru` после DNS A-записи
- [x] Зарегистрировать ноду `eu-nl-1` в `vpn_nodes`
- [x] Проверить Provisioner: create/update/delete через официальный API 3x-ui
- [x] Проверить Provisioner production flow: create client на ноде
- [x] Проверить Sub Hub: валидный токен отдаёт VLESS bundle
- [x] Провести production E2E: Telegram Bot -> Backend -> Provisioner -> 3x-ui -> Xray -> Subscription Hub

### Этап 6: Nginx + TLS

- [ ] Nginx конфиг (reverse proxy для Backend и Sub Hub)
- [ ] Let's Encrypt / сертификат

### Этап 7: Production-ready

- [x] Зарегистрировать первую VPN-ноду в Backend (таблица vpn_nodes)
- [x] Закрепить production PostgreSQL volume `balagan_postgres_data`
- [x] Развернуть Core из репозитория BALAGAN-STUFF через GitHub Deploy Key
- [x] Проверить автозапуск Docker Compose сервисов (`restart: unless-stopped`)
- [x] Проверить health checks Backend и Subscription Hub
- [ ] backup.sh (cron каждую ночь)
- [ ] health_check.sh
- [ ] Мониторинг (uptime, PostgreSQL, Provisioner)
- [ ] Логирование в файлы

---

## MVP (10 Июля 2026)

Минимальный набор для запуска:

1. Пользователь приходит в бота → регистрируется.
2. Выбирает тариф → платит через Robokassa.
3. Получает VPN-конфигурацию (subscription-ссылка).
4. Подключается к VPN-нодам.
5. Через 30 дней подписка истекает → VPN-доступ блокируется.
