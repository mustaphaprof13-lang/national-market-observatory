#!/usr/bin/env bash
set -Eeuo pipefail

# Destructive restore. Requires an explicit confirmation value.
command -v docker >/dev/null 2>&1 || { echo "Docker is required." >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker Compose is required." >&2; exit 1; }

if [[ $# -ne 1 || ! -f "$1" || ! -s "$1" ]]; then
  echo "Usage: $0 path/to/nmo-postgres-backup.dump" >&2
  exit 2
fi

backup_file="$1"
if [[ "${CONFIRM_DATABASE_RESTORE:-}" != "YES" ]]; then
  echo "This replaces objects in the configured database." >&2
  echo "Set CONFIRM_DATABASE_RESTORE=YES only after verifying the target and backup." >&2
  exit 2
fi

echo "Validating PostgreSQL backup archive..."
docker compose exec -T db pg_restore --list < "$backup_file" >/dev/null

echo "Stopping the API to prevent writes during restore..."
docker compose stop api

echo "Restoring $backup_file into the configured PostgreSQL database..."
if ! docker compose exec -T db sh -ec 'pg_restore --clean --if-exists --no-owner --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$backup_file"; then
  echo "Restore failed. API remains stopped; inspect the database before restarting it." >&2
  exit 1
fi

echo "Restore completed. Starting the API..."
docker compose start api
echo "Restore finished. Verify application data and logs before reopening access."
