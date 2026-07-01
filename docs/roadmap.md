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

### Этап 1: Backend (ТЕКУЩИЙ)

- [x] SQLAlchemy 2.x модели (backend/app/db/models.py)
- [x] Alembic: первая миграция (все 10 таблиц)
- [ ] Применить миграцию на Core Server
- [x] Repositories (user, subscription, payment, vpn_client, vpn_node, provisioning)
- [x] Services (user, plan, subscription, payment, token, provisioning)
- [x] API v1 эндпоинты (users, plans, subscriptions, payments, tokens)
- [ ] Internal API (provisioner jobs, sub_hub bundle)
- [x] Robokassa webhook
- [ ] Dockerfile для Backend
- [ ] docker-compose.yml (postgres + backend)
- [x] Тесты Repository Layer + Service Layer + API Layer

### Этап 2: Provisioner

- [ ] Xray Client (auth, CRUD, UUID-ротация)
- [ ] Worker (polling jobs, execute, report)
- [ ] Reconciler (30-минутная сверка)
- [ ] Retry с backoff
- [ ] Dockerfile
- [ ] Добавить в docker-compose.yml

### Этап 3: Telegram Bot

- [ ] /start — регистрация
- [ ] /status — статус подписки + subscription-ссылка
- [ ] /buy — выбор тарифа + Robokassa URL
- [ ] /help
- [ ] Уведомления (истечение подписки, успешная оплата)
- [ ] Admin-команды (/grant, /ban, /info)
- [ ] Dockerfile
- [ ] Добавить в docker-compose.yml

### Этап 4: Subscription Hub

- [ ] GET /sub/{token} → VLESS URI bundle
- [ ] Заголовки: profile-title, subscription-userinfo
- [ ] Dockerfile
- [ ] Добавить в docker-compose.yml

### Этап 5: Nginx + TLS

- [ ] Nginx конфиг (reverse proxy для Backend и Sub Hub)
- [ ] Let's Encrypt / сертификат

### Этап 6: Production-ready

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
