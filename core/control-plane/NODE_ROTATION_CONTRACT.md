# Контракт ротации Core и runner (ADR 0032)

Реальные серверы и deployment этой реализацией не изменяются. Runner владеет
`rotation_runtime.py`, `rotation_runner.py`, `workers.py`; API не запускает I/O.

## Python

`control_plane.node_rotations.transition_operation(session, op_id, expected_stage,
stage, updates=None) -> NodeRotation` использует синхронный SQLAlchemy Session,
атомарную проверку stage/version и самостоятельно делает commit. `expected_stage`
принимает строку или коллекцию строк. Повтор уже выполненного перехода возвращает
текущее состояние без повторного применения updates. Другой победивший переход —
`InvalidTransition`. Для внешних действий runner держит PostgreSQL advisory lock
на отдельном соединении весь шаг: DB CAS не заменяет блокировку Terraform/DNS.

Модель `control_plane.models.NodeRotation`: UUID `id`, `target_node_id` (существующий
logical Node), `source_name`, `stage`, уникальный nullable `active_slot=source_name`,
`actor_admin_id`, `approved_by`, `rejected_by`, `cancelled_by`, `candidate_id` (строка),
`candidate_ip`, `test_hostname`, `test_subscription_url` (ТОЛЬКО ConfigCipher
ciphertext), `old_server_id`, `old_server_ip`, `old_provider`,
`old_retirement_mode` (`manual` по умолчанию либо `managed`), `selected_network`,
`attempted_networks` (JSON список строк), `switched_at`, `retirement_at`,
`cleanup_completed_at`, `test_cleanup_completed_at`, `old_retired_at`,
`rollback_completed_at`, `failed_stage`, `failure_code` (без секретов),
`attempt_count`, `next_attempt_at`, `version`, `retry_of_id`, timestamps.

Runner сохраняет `ConfigCipher.encrypt(url)` через updates; plain URL отвергается.
API расшифровывает URL только для allowlisted администратора в `awaiting_test`.
В audit/event payload URL не записывается. Secret-bearing runtime manifest/state
хранятся вне БД и Git. `failure_code` — короткий machine code, не exception text.

Первый переход в `switched` означает подтверждённый фактический DNS cutover:
helper устанавливает `switched_at=now`, `retirement_at=now+3h`. Их нельзя задавать
заранее или переносить повторным нажатием. Новая Node/assignments API не создаёт;
тест изолирован от production, logical node ID сохраняется runner при cutover.

Этапы: `confirmation → queued → provisioning → awaiting_test → migrating →
switched → waiting_retirement → complete`. `approve` единственный переводит
`awaiting_test → migrating` с `approved_by`. `reject` переводит `awaiting_test →
cleanup → rejected`; `cancel` до migrating переводит в cleanup, после её успеха —
cancelled (confirmation можно отменить сразу). Terminal освобождает active_slot.
`failed` сохраняет слот и `failed_stage`: до switch разрешён recovery в cleanup;
после switch нужен `rolling_back → cleanup` с подтверждённым rollback. Автоповтор
опасного этапа через family API отсутствует. Retry создаёт новую confirmation
операцию только для rejected с cleanup_completed_at, копирует attempted_networks;
уникальный retry_of_id делает двойное нажатие идемпотентным. Start снова требует
отдельного подтверждения стоимости.

Переход cleanup→rejected/cancelled подтверждает физическое удаление кандидата и
DNS: helper ставит cleanup_completed_at. Успешный complete требует
test_cleanup_completed_at; managed retirement также требует old_retired_at и
истечения retirement_at. Для manual старый сервер оставлен оператору, complete
возможен после уборки теста без удаления сервера.

`NodeRotationEvent`: UUID id/operation_id, sequence, event_type, stage,
notification_pending, delivered_admin_ids JSON, notification_attempts,
notification_available_at, created_at. Смена этапа и event пишутся одной
транзакцией. Runner отправляет всем настроенным rotation admin IDs и фиксирует
получателей через `acknowledge_notification`; повтор после сбоя допустим.

## Family API

Все маршруты требуют отдельный `X-Family-Key` и `X-Family-Admin-Id` в
`Settings.node_rotation_admin_ids` (пустой default отключает API). Targets берутся
из `Settings.node_rotation_source_names`, default `["neth1"]`. Никакие IP, SSH
параметры, cloud IDs или произвольные host mapping от клиента не принимаются.

- `GET /api/v1/family/node-rotations?source_name=neth1`: текущая/последняя или null.
- `POST .../prepare {"source_name":"neth1"}`: confirmation, без платных действий.
- `GET .../{id}`: состояние и preview только в awaiting_test.
- `POST .../{id}/start {"confirmed":true}`: queued, дополнительное подтверждение.
- `POST .../{id}/approve`: migrating, телефонный тест подтверждён.
- `POST .../{id}/reject {"confirmed":true}`: cleanup.
- `POST .../{id}/retry`: новая confirmation после rejected и cleanup.
- `POST .../{id}/cancel {"confirmed":true}`: подтверждённая отмена.

Ответ включает id, source_name, target_node_id, stage, version, candidate_ip,
test_hostname, test_subscription_url (preview), switched_at, retirement_at,
cleanup_completed_at, failure_code, failed_stage, timestamps и can_retry.
Все ответы Cache-Control: no-store. Ошибка stage/concurrent race — 409.

Миграция `0018_node_rotations.py`, revision `0018`, down_revision `0017`.

## Готовые helpers миграции и fence

- `checkpoint_operation(session, op_id, updates=None, *, expected_stage=None,
  **fields)` сохраняет поля без смены stage. `runtime_state` — JSON только с
  безопасными flags/IDs/путями; верхний уровень объединяется с прежним состоянием.
  URL/секретные поля запрещены. Recovery snapshot неизменяем.
- `quiesce_rotation_node(session, op_id) -> bool`: после approve создание новых
  user-команд fenced; ранее созданные доставляются старой ноде. Когда все они
  terminal, helper фиксирует `dispatch_fenced=True` и возвращает true. Только
  после этого runner останавливает source node_agent и копирует identity/journal.
- `candidate_capabilities_ready(session, op_id, started_after,
  enabled_instance_ids) -> bool`: проверяет подключение и свежий capability report
  с явно перечисленными ready inbound.
- `apply_rotation_migration(session, op_id, enabled_instance_ids, *,
  started_after=None, config_cipher=None, public_url="https://core.example",
  command_deadline_seconds=3600) -> NodeRotation | None`: пока свежих capabilities
  нет, возвращает None. Передавайте started_after запуска candidate из journal.
  Отключает исключённые inbound, сохраняет logical Node ID, сбрасывает actual state
  и повторяет актуальные active/suspended/delete состояния только этой ноды.
  Снятие fences, replay и `migration_applied_at` пишутся одной транзакцией.
- `rotation_readiness(session, op_id, started_after) -> bool`: требует fresh
  connected/heartbeat, capability report, отсутствие pending user-команд и
  подтверждённые assignment/client-config revisions после migration_applied_at.
  Идентичное содержимое URI не отменяет требование свежего readback.
- `restore_rotation_node(session, op_id) -> NodeRotation`: вызывается только
  после физической остановки candidate и восстановления source runtime. Возвращает
  original inbound.status и публикацию прежних configs, аннулирует незавершённые
  candidate-команды, снимает fences и повторяет текущие desired состояния source.
  Повтор идемпотентен. Snapshot сохраняется при approve, до нового capability report.

Дополнительные durable поля: `runtime_state`, `commands_fenced`, `dispatch_fenced`,
`migration_started_at` (approve), `migration_applied_at`. Fanout/reconcile,
dispatcher и rotation service используют один Node row lock в PostgreSQL, чтобы
проверка fence и создание/claim команды не расходились при конкурентных запросах.
DB event/version создаётся и для checkpoint, но notification_pending для него false.

POST .../{id}/recover {confirmed:true}: только rotation admin, failed→cleanup до switch либо failed→rolling_back после switch. Повтор idempotent в выбранной recovery phase, попытка и history сохраняются; cloud create не выполняется.
