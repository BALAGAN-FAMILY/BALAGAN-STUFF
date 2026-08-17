#!/usr/bin/env bash
set -euo pipefail

backup_dir="${BALAGAN_BACKUP_DIR:-/var/backups/balagan-postgres}"
backup_max_age_minutes="${BALAGAN_BACKUP_MAX_AGE_MINUTES:-2160}"

if [[ ! "$backup_max_age_minutes" =~ ^[0-9]+$ ]]; then
  echo "BALAGAN_BACKUP_MAX_AGE_MINUTES must be a non-negative integer" >&2
  exit 2
fi

systemctl is-active --quiet balagan-core nginx postgresql
curl --fail --silent --show-error --max-time 5 http://127.0.0.1:8080/health \
  >/dev/null
pg_isready --quiet --host 127.0.0.1 --port 5432 --dbname balagan

recent_backup="$({
  find "$backup_dir" -maxdepth 1 -type f -name 'balagan-*.dump' \
    -mmin "-$backup_max_age_minutes" -print -quit
} 2>/dev/null)"
if [[ -z "$recent_backup" ]]; then
  echo "No recent BALAGAN PostgreSQL backup found" >&2
  exit 1
fi

printf 'BALAGAN Core health check passed\n'
