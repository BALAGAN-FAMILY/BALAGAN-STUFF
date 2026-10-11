# Ограниченные роли PostgreSQL (A03)

Рабочие роли: `balagan_core_runtime`, `balagan_billing_runtime`.
Владельцы БД/объектов: `balagan_core_migrate`, `balagan_billing_migrate`.
Пароли независимы, генерируются на сервере, не попадают в Git или аргументы CLI.

Важно: синтетический прогон исторических миграций с пустой БД выявил старые
ошибки и под `postgres`: Core — DuplicateColumn `runtime_status`, Billing —
DependentObjectsStillExist при перестройке `orders`. Сам A03 их не исправлял.
При последующей консолидации Git эти исторические миграции исправлены;
обе цепочки и повторный no-op проверены на одноразовом PostgreSQL 16.
Это не полный тест развёртывания проекта с нуля. См. [Git и восстановление](git-and-recovery.md).
Проверки ролей выполнены на синтетической текущей схеме и отдельно на её DDL;
это не подтверждение исправности установки с нуля. Рабочие БД уже на head:
Core `0017`, Billing `billing_0015`; при смене ролей допускается только no-op
`upgrade head`, не непроверенные новые миграции. Не использовать `stamp head`
для обхода ошибок на реальных данных: stamp применялся только к одноразовой
синтетической схеме тестового стенда.

## Подготовка

Сохранить закрытый `pg_dump -Fc` обеих БД и метаданные прав/владельцев на сервере.
Проверить архивы через `pg_restore --list`; не выгружать клиентские данные локально.

Воспроизводимые проверки: `pytest infra/postgres/tests -q`. Интеграционный тест
требует `A03_TEST_ADMIN_DSN` одноразового PostgreSQL 16; создаёт БД/роли со
случайным префиксом `t_a03_`, проверяет DML, DDL-запреты, будущие default grants,
межбазовую изоляцию и сохранение финансовых column grants, затем удаляет только
свои тестовые БД/роли. Без DSN этот тест пропускается. Не направлять его в production.
Под root создать каталог `/etc/balagan/db-roles` (0700), файлы (0600).
Секретный JSON для `infra/postgres/provision_roles.py` имеет структуру:

```json
{
  "admin_dsn": "postgresql://postgres:REPLACE@postgres:5432/postgres",
  "databases": [
    {"database": "balagan", "runtime": "balagan_core_runtime",
     "migrator": "balagan_core_migrate", "runtime_password": "REPLACE_32_OR_MORE",
     "migrator_password": "REPLACE_32_OR_MORE"},
    {"database": "balagan_billing", "runtime": "balagan_billing_runtime",
     "migrator": "balagan_billing_migrate", "runtime_password": "REPLACE_32_OR_MORE",
     "migrator_password": "REPLACE_32_OR_MORE"}
  ]
}
```

Передавать JSON **через stdin** одноразовому Python-процессу с psycopg в сети БД,
не через shell interpolation. Без `--apply` скрипт только валидирует вход.
С `--apply` роли создаются/настраиваются, владение и ACL меняются транзакционно
для каждой БД; lock_timeout 2s, statement_timeout 30s. При отказе не запускать
runtime до завершения проверки. Для повторного запуска использовать **тот же**
секретный JSON: смена паролей на случайные новые оборвёт доступ приложений.
Нестандартные схемы/функции/владельцы требуют отдельной проверки, скрипт откажет.

В рабочий `.env` попадают только `BALAGAN_CORE_DATABASE_URL` и
`BALAGAN_BILLING_DATABASE_URL` с рабочими ролями (URL-encoded passwords).
`POSTGRES_PASSWORD` используется только контейнером БД; не менять его при этом
исправлении. Не хранить миграционные файлы в каталоге CA, монтируемом в Core.

## Миграции и запуск

В `core-migrate.env` записать `BALAGAN_CORE_DATABASE_URL` с миграционной ролью.
В `billing-migrate.env` — `BALAGAN_BILLING_DATABASE_URL` с миграционной ролью и
настройки, необходимые для валидации Billing Settings (service key, Core admin
key, provider и его настройки). Эти env-файлы доступны только maintenance job.

Использовать основной Compose вместе с `release/compose.database-migrations.yml`,
выбрав `--profile database-maintenance`. До обновления приложений выполнить
`run --rm --no-deps core_migrate` и затем `run --rm --no-deps billing_migrate`.
Предварительно собрать эти сервисы из **того же релиза**, что и runtime; при
выкладке готовых production images override должен закрепить одинаковые images
для runtime/migrate соответствующего приложения. Не запускать старую Git-копию
поверх более нового рабочего образа. Job не запускает HTTP, polling или оплату.

Затем запустить runtime, который больше не выполняет Alembic. Проверить:

- Core/Billing `/health` возвращают 200, публичный GET webhook возвращает 405;
- нет ошибок прав в логах и циклических рестартов, WSS нод восстановлены;
- фактический `current_user` каждого приложения — соответствующий runtime;
- DML и новые последовательности разрешены, DDL/TRUNCATE/TEMP/SET ROLE,
  запись Alembic и CONNECT к соседней прикладной БД запрещены;
- права чтения финансовой выгрузки и административный `pg_dump` сохранены.

Ansible fail-closed: требуются `core_database_url`, `core_billing_database_url`,
`core_database_roles_ready: true`, `core_database_migrations_ready: true`.
Флаги означают уже завершённую подготовку **этого релиза**, не автоматический
обход процедуры. Исходный playbook не управляет миграционными секретами.

## Откат

Сохранить исходные inspect/Compose/env в закрытом ops-каталоге. При неготовности
нового runtime остановить его и запустить сохранённый контейнер с исходным
postgres URL. `postgres` всё ещё суперпользователь и работает с новым владельцем
объектов. Не восстанавливать dump поверх новых платежей/подписок: смена ролей
не меняет прикладную схему/строки и не требует восстановления пользовательской БД.
Откат приложения не откатывает ACL; исправлять их отдельно по метаданным аудита.

Основание: [права PostgreSQL 16](https://www.postgresql.org/docs/16/ddl-priv.html),
[default privileges](https://www.postgresql.org/docs/16/sql-alterdefaultprivileges.html).
