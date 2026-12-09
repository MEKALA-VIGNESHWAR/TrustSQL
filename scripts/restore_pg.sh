#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: $0 <backup_file.sql.gz>"
  exit 1
fi

BACKUP_FILE="$1"
if [ ! -f "${BACKUP_FILE}" ]; then
  echo "Backup file not found: ${BACKUP_FILE}"
  exit 1
fi

gunzip -c "${BACKUP_FILE}" | docker compose -f docker-compose.prod.yml exec -T postgres-app \
  psql -U "${POSTGRES_APP_USER:-trustsql}" -d "${POSTGRES_APP_DB:-trustsql_app}" -v ON_ERROR_STOP=1

echo "Restore completed from ${BACKUP_FILE}"
