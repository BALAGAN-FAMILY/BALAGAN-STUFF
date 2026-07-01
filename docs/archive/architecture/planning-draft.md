# Архитектура

Рабочий язык документации проекта — русский язык.

Этот каталог предназначен для архитектурных заметок будущей платформы BALAGAN / STUFF.

На текущем этапе репозиторий является организационным. Он не задает общий runtime, контейнеры, runtime базы данных, VPN runtime, payment runtime или production deploy.

Первые архитектурные документы должны описывать:

- границы модулей;
- ответственность `apps/bot`, `apps/web`, `apps/admin`, `services/billing`, `services/subscriptions`, `services/provisioning` и `services/analytics`;
- безопасные границы переноса между BALAGAN и StuffNET;
- production-ограничения, которые нельзя менять без отдельного migration plan и rollback point.

