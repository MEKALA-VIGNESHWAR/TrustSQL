# TrustSQL Operations Runbook

## Deploy / Update
```bash
git pull origin main
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
```

## Rollback
```bash
git checkout <previous-good-tag-or-sha>
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
# If a migration must be reverted:
docker compose -f docker-compose.prod.yml run --rm migrate alembic downgrade -1
```

## Backup & Restore
- **Backup**: `./scripts/backup_pg.sh` (writes timestamped `.sql.gz` under `./backups/`)
- **Restore**: `./scripts/restore_pg.sh ./backups/trustsql_app_<timestamp>.sql.gz`

## Rotate Secrets
1. **`JWT_SECRET`**: Update in `.env.production` and restart `backend` (existing short-lived tokens expire within `JWT_EXPIRE_MINUTES`).
2. **`ENCRYPTION_KEY`**: Re-encrypt stored `data_sources.encrypted_dsn` rows with the new Fernet key before swapping `ENCRYPTION_KEY` in `.env.production`.
3. **`LLM_API_KEY`**: Update in `.env.production` and run `docker compose -f docker-compose.prod.yml up -d backend`.

## Common Failures
- **Backend refuses to start (`Pending Alembic migrations detected`)**: Run `docker compose -f docker-compose.prod.yml run --rm migrate alembic upgrade head`.
- **`/api/ready` returns 503**: Check `postgres-app` health (`docker compose -f docker-compose.prod.yml ps`) and `/app/data/chroma` volume permissions.
- **429 `DAILY_QUOTA_EXCEEDED` / `DAILY_BUDGET_EXCEEDED`**: Adjust `DAILY_QUESTION_QUOTA` or `DAILY_LLM_BUDGET_USD` in `.env.production` and restart `backend`.
