# balagan-platform

`balagan-platform` — новый общий репозиторий BALAGAN / STUFF.

Рабочий язык документации проекта — русский язык.

Репозиторий нужен для постепенного и контролируемого слияния текущего проекта BALAGAN и отдельных идей/модулей из StuffNET. Production пока остается в старом репозитории BALAGAN. Этот репозиторий не является production-сервисом и не должен подключаться к реальным пользователям, подпискам, платежам, 3x-ui или Xray без отдельного решения.

StuffNET используется как источник backend-идей: billing, referral, admin, service/repository-подход, webhook idempotency и модель подписок/устройств/нод. BALAGAN остается ориентиром для текущего bot/web, пользовательского сценария и production-flow.

## Текущий объем

Сейчас репозиторий содержит только организационную структуру и документы планирования.

На этом этапе намеренно не добавлены:

- Docker;
- docker compose;
- FastAPI runtime;
- PostgreSQL runtime;
- Alembic runtime;
- общий runtime-пакет конфигурации;
- общий runtime-пакет зависимостей;
- VPN-логика;
- платежные интеграции;
- интеграции с 3x-ui, Xray или Marzban;
- production deploy.

Команда небольшая, поэтому окружение разработчики настраивают локально сами. Общую runtime-инфраструктуру можно добавить позже отдельным решением.

## Структура

```text
balagan-platform/
├── apps/
│   ├── bot/
│   ├── web/
│   └── admin/
├── services/
│   ├── billing/
│   ├── subscriptions/
│   ├── provisioning/
│   └── analytics/
├── docs/
│   ├── audit/
│   ├── architecture/
│   ├── merge/
│   └── legal/
├── scripts/
│   ├── migration/
│   ├── maintenance/
│   └── backup/
├── README.md
├── .gitignore
└── .env.example
```

## Правила безопасности

Нельзя коммитить:

- реальные `.env` файлы;
- секреты и токены;
- пользовательские данные;
- production базы данных и дампы;
- платежные данные;
- production-конфиги 3x-ui, Xray, Marzban или серверов;
- приватные ключи;
- бэкапы.

Production-данные и production-конфигурация должны оставаться вне этого репозитория.

