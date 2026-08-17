#!/usr/bin/env bash
set -euo pipefail

umask 077

backup_dir="${BALAGAN_BACKUP_DIR:-/var/backups/balagan-postgres}"
database_name="${BALAGAN_DATABASE_NAME:-balagan}"
retention_days="${BALAGAN_BACKUP_RETENTION_DAYS:-14}"
pg_dump_bin="${PG_DUMP_BIN:-pg_dump}"
pg_restore_bin="${PG_RESTORE_BIN:-pg_restore}"

case "$backup_dir" in
  /*) ;;
  *) echo "BALAGAN_BACKUP_DIR must be absolute" >&2; exit 2 ;;
esac

if [[ "$backup_dir" == "/" || "$backup_dir" == "/var" || "$backup_dir" == "/var/backups" ]]; then
  echo "BALAGAN_BACKUP_DIR is too broad" >&2
  exit 2
fi

if [[ ! "$database_name" =~ ^[a-zA-Z0-9_-]+$ ]]; then
  echo "BALAGAN_DATABASE_NAME contains unsupported characters" >&2
  exit 2
fi

if [[ ! "$retention_days" =~ ^[0-9]+$ ]]; then
  echo "BALAGAN_BACKUP_RETENTION_DAYS must be a non-negative integer" >&2
  exit 2
fi

install -d -m 0700 "$backup_dir"

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
final_path="$backup_dir/$database_name-$stamp.dump"
temporary_path="$(mktemp "$backup_dir/.$database_name-$stamp.XXXXXX.dump")"

cleanup() {
  rm -f -- "$temporary_path"
}
trap cleanup EXIT

"$pg_dump_bin" --format=custom --file="$temporary_path" "$database_name"
"$pg_restore_bin" --list "$temporary_path" >/dev/null
chmod 0600 "$temporary_path"
mv -- "$temporary_path" "$final_path"
trap - EXIT

(
  cd "$backup_dir"
  sha256sum "$(basename "$final_path")" >"$(basename "$final_path").sha256"
)

find "$backup_dir" -maxdepth 1 -type f \
  \( -name "$database_name-*.dump" -o -name "$database_name-*.dump.sha256" \) \
  -mtime "+$retention_days" -delete

printf 'Created verified PostgreSQL backup: %s\n' "$final_path"
