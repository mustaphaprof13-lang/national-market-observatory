#!/usr/bin/env bash
set -Eeuo pipefail

# Destructive restore from an age-encrypted PostgreSQL custom-format backup.
command -v docker >/dev/null 2>&1 || { echo "Docker is required." >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker Compose is required." >&2; exit 1; }
command -v age >/dev/null 2>&1 || { echo "age is required to decrypt backups." >&2; exit 1; }

if [[ $# -ne 1 || ! -f "$1" || ! -s "$1" ]]; then
  echo "Usage: $0 path/to/nmo-postgres-backup.dump.age" >&2
  exit 2
fi
: "${AGE_IDENTITY_FILE:?Set AGE_IDENTITY_FILE to the private age identity file}"
if [[ ! -f "$AGE_IDENTITY_FILE" || ! -r "$AGE_IDENTITY_FILE" ]]; then
  echo "AGE_IDENTITY_FILE must point to a readable private identity file." >&2
  exit 2
fi
backup_file="$1"
if [[ "${CONFIRM_DATABASE_RESTORE:-}" != "YES" ]]; then
  echo "This replaces objects in the configured database." >&2
  echo "Set CONFIRM_DATABASE_RESTORE=YES only after verifying the target and backup." >&2
  exit 2
fi

# Protect the private decryption identity from group/other access before use.
chmod 600 "$AGE_IDENTITY_FILE"

echo "Decrypting and validating PostgreSQL backup archive..."
age -d -i "$AGE_IDENTITY_FILE" "$backup_file" \
  | docker compose exec -T db pg_restore --list >/dev/null

echo "Stopping the API to prevent writes during restore..."
docker compose stop api

echo "Restoring encrypted backup into the configured PostgreSQL database..."
if ! age -d -i "$AGE_IDENTITY_FILE" "$backup_file" \
  | docker compose exec -T db sh -ec 'pg_restore --clean --if-exists --no-owner --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; then
  echo "Restore failed. API remains stopped; inspect the database before restarting it." >&2
  exit 1
fi

echo "Restore completed. Starting the API..."
docker compose start api
echo "Restore finished. Verify application data and logs before reopening access."
