#!/bin/bash
set -euo pipefail

# Local or server database dump. Does not print credentials.
# Usage (from the repo root, with .env present):
#   ./backup_db.sh
# Optional: BACKUP_DIR=/path COMPOSE_PROJECT=td_main ./backup_db.sh

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKUP_DIR="${BACKUP_DIR:-$SCRIPT_DIR/backups}"
TIMESTAMP="$(date +"%Y%m%d_%H%M%S")"
BACKUP_FILE="$BACKUP_DIR/db_backup_$TIMESTAMP.sql"

if [ -f "$SCRIPT_DIR/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$SCRIPT_DIR/.env"
  set +a
fi

POSTGRES_USER="${POSTGRES_USER:-torquedigital}"
POSTGRES_DB="${POSTGRES_DB:-torquedigital}"

mkdir -p "$BACKUP_DIR"

compose_cmd=(docker compose)
if [ -n "${COMPOSE_PROJECT:-}" ]; then
  compose_cmd+=(-p "$COMPOSE_PROJECT")
fi

"${compose_cmd[@]}" exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > "$BACKUP_FILE"
gzip "$BACKUP_FILE"
find "$BACKUP_DIR" -name "db_backup_*.sql.gz" -type f -mtime +7 -delete

echo "Backup completed: ${BACKUP_FILE}.gz"
