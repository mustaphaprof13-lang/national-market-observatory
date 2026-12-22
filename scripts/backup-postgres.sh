#!/usr/bin/env bash
set -Eeuo pipefail

# Create a PostgreSQL custom-format backup using the running Compose database.
# Backup files contain sensitive data; encrypt off-host copies.
command -v docker >/dev/null 2>&1 || { echo "Docker is required." >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker Compose is required." >&2; exit 1; }

BACKUP_DIR="${BACKUP_DIR:-./backups}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
backup_file="$(mktemp "$BACKUP_DIR/nmo-postgres-$timestamp.XXXXXX.dump")"

cleanup() {
  if [[ -n "${backup_file:-}" && -f "$backup_file" ]]; then rm -f "$backup_file"; fi
}
trap cleanup ERR INT TERM

echo "Creating PostgreSQL backup: $backup_file"
docker compose exec -T db sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "$backup_file"
if [[ ! -s "$backup_file" ]]; then echo "Backup is empty; refusing to keep it." >&2; exit 1; fi
trap - ERR INT TERM
chmod 600 "$backup_file"
echo "Backup completed. Store an encrypted copy outside this machine."
