# Roadmap BALAGAN

Дата начала: Июль 2026.  
Дедлайн MVP: 10 Июля 2026.

---

## Этапы реализации

### Этап 0: Инфраструктура (ЗАВЕРШЕНО)

- [x] Core Server настроен (Ubuntu 24.04 + Docker + PostgreSQL 16)
- [x] Безопасность: UFW, Fail2Ban, SSH-ключи
- [x] Репозиторий BALAGAN-STUFF структурирован
- [x] Документация и ADR созданы

### Этап 1: Backend (ЗАВЕРШЕНО ЛОКАЛЬНО)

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

### Этап 2: Provisioner (ЗАВЕРШЕНО ЛОКАЛЬНО)

- [x] Xray Client (auth, CRUD, UUID-ротация)
- [x] Worker (polling jobs, execute, report)
- [x] Reconciler (30-минутная сверка)
- [x] Retry с backoff
- [x] Dockerfile
- [x] Добавить в docker-compose.yml

### Этап 3: Telegram Bot (ЗАВЕРШЕНО ЛОКАЛЬНО)

- [x] /start — регистрация
- [x] Главное меню и статус подписки + subscription-ссылка
- [x] Выбор тарифа + Robokassa URL
- [x] Инструкции, поддержка, FAQ
- [x] Уведомления об истечении подписки
- [x] Admin-команды (/stats, /grant, /ban, /unban, /checksub, /getlink)
- [x] Dockerfile
- [x] Добавить в docker-compose.yml

### Этап 4: Subscription Hub (ЗАВЕРШЕНО ЛОКАЛЬНО)

- [x] GET /sub/{token} → VLESS URI bundle
- [x] GET /sub/{token}/qr
- [x] Заголовки: profile-title, subscription-userinfo
- [x] Dockerfile
- [x] Добавить в docker-compose.yml

### Этап 5: Первая VPN-нода (ТЕКУЩИЙ)

- [x] Подготовить VPS первой ноды (Ubuntu update, UFW, Fail2Ban, nginx, certbot)
- [x] Установить 3x-ui + Xray на VPS первой ноды
- [x] Создать VLESS TCP Reality inbound
- [x] Включить Xray access.log для limitIp
- [x] Выпустить TLS для `panel.nl1.balaganet.ru` после DNS A-записи
- [ ] Зарегистрировать ноду в `vpn_nodes`
- [ ] Проверить Provisioner: create/update/disable клиента на ноде
- [ ] Проверить Sub Hub: валидный токен отдаёт VLESS bundle

### Этап 6: Nginx + TLS

- [ ] Nginx конфиг (reverse proxy для Backend и Sub Hub)
- [ ] Let's Encrypt / сертификат

### Этап 7: Production-ready

- [ ] Зарегистрировать VPN-ноды в Backend (таблица vpn_nodes)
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
