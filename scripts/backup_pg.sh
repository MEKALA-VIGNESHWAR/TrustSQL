#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-./backups}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/trustsql_app_${TIMESTAMP}.sql.gz"

mkdir -p "${BACKUP_DIR}"
docker compose -f docker-compose.prod.yml exec -T postgres-app \
  pg_dump -U "${POSTGRES_APP_USER:-trustsql}" -d "${POSTGRES_APP_DB:-trustsql_app}" --clean --if-exists \
  | gzip > "${OUT_FILE}"

echo "Backup written to ${OUT_FILE}"
