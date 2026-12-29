#!/usr/bin/env bash
set -Eeuo pipefail

# Create an encrypted PostgreSQL custom-format backup from the Compose database.
# age is required so plaintext database dumps are never written to disk.
command -v docker >/dev/null 2>&1 || { echo "Docker is required." >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker Compose is required." >&2; exit 1; }
command -v age >/dev/null 2>&1 || { echo "age is required to encrypt backups." >&2; exit 1; }
: "${BACKUP_AGE_RECIPIENT:?Set BACKUP_AGE_RECIPIENT to the age public recipient}"

BACKUP_DIR="${BACKUP_DIR:-./backups}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
backup_file="$(mktemp "$BACKUP_DIR/nmo-postgres-$timestamp.XXXXXX.dump.age")"

backup_complete=0
cleanup() {
  if [[ "$backup_complete" -ne 1 && -n "${backup_file:-}" && -f "$backup_file" ]]; then
    rm -f "$backup_file"
  fi
}
trap cleanup EXIT

echo "Creating encrypted PostgreSQL backup: $backup_file"
# pipefail ensures pg_dump or age failures remove the incomplete ciphertext.
docker compose exec -T db sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' \
  | age -r "$BACKUP_AGE_RECIPIENT" > "$backup_file"
if [[ ! -s "$backup_file" ]]; then echo "Backup is empty; refusing to keep it." >&2; exit 1; fi

chmod 600 "$backup_file"
backup_complete=1
echo "Encrypted backup completed. Keep the age identity separately and store an off-host copy."
