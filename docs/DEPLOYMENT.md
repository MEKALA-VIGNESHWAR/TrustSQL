# TrustSQL Deployment & Operations Runbook

This guide covers deploying TrustSQL on a single Linux VM using Docker Compose, automatic TLS via Caddy, pre-startup Alembic migrations, Prometheus/OpenTelemetry observability, and database backup/restore procedures.

> **Single-Instance Topology Note**: TrustSQL uses a SQL-persisted bounded worker pool (`background_jobs`) and a local persistent ChromaDB volume (`CHROMA_PERSIST_DIR`). Run a single `backend` container per VM volume; horizontal multi-replica scaling requires externalizing ChromaDB and adding distributed job-claim locking on PostgreSQL.

---

## 1. Prerequisites

- Linux host (2+ vCPU, 4+ GB RAM, 20+ GB SSD recommended) with **Docker Engine 24+** and **Docker Compose v2**.
- DNS `A` record pointing your domain (`TRUSTSQL_DOMAIN`) to the VM's public IP with TCP ports `80` and `443` reachable.

---

## 2. Environment Configuration

Copy `.env.production.example` to `.env.production` and generate strong cryptographic secrets:

```bash
cp .env.production.example .env.production
python3 -c "from cryptography.fernet import Fernet; print('ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
python3 -c "import secrets; print('JWT_SECRET=' + secrets.token_hex(32))"
```

### Key Environment Variables

| Variable | Required (Prod) | Description |
| :--- | :--- | :--- |
| `APP_ENV` | Yes (`production`) | Enforces `AUTH_ENABLED=true`, disables `/docs` & `/openapi.json`, enables `TrustedHostMiddleware` & pending-migration startup check. |
| `APP_DB_URL` | Yes | SQLAlchemy URL for application state (`postgresql+psycopg://...`). |
| `JWT_SECRET` | Yes | 32+ byte random signing key for short-lived access tokens. |
| `ENCRYPTION_KEY` | Yes | URL-safe base64 Fernet key encrypting stored data-source DSNs. |
| `SERVER_SOURCES_JSON` | Optional | JSON list of operator-approved target databases (`postgresql`, `sqlite`, `duckdb`, `mysql`) with least-privilege read-only credentials. |
| `LLM_PROVIDER` / `LLM_API_KEY` | Yes (Live AI) | `anthropic` (with `LLM_API_KEY`) or `ollama` (with `OLLAMA_URL`). |
| `LLM_MODEL` / `LLM_MODEL_FAST` | Optional | Primary SQL generator (`claude-sonnet-5-5`) and fast explainer (`claude-haiku-5-5`). |
| `QUERY_TIMEOUT_S` / `ROW_LIMIT` | Optional | Per-query read-only execution timeout (`10s`) and max returned rows (`1000`). |
| `DAILY_QUESTION_QUOTA` / `DAILY_LLM_BUDGET_USD` | Optional | Per-workspace daily usage guardrails (`500` questions, `$5.00`). |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD` / `SMTP_FROM_EMAIL` | Optional | SMTP server for scheduled report & alert delivery (falls back to `REPORT_OUTBOX_DIR` JSON persistence when `SMTP_HOST` is unset). |
| `DATASET_RETENTION_HOURS` | Optional | Retention window (`24` hours) before abandoned unimported upload files are purged. |
| `CORS_ORIGINS` / `TRUSTED_HOSTS` | Yes | Comma-separated allow-lists for browser origins and HTTP `Host` headers. |

---

## 3. Launch, Migrations & Verification

```bash
# Build images, run one-shot `alembic upgrade head`, and start services:
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build

# Check liveness, readiness (app DB + target DB + ChromaDB), and Prometheus metrics:
curl -fsS https://$TRUSTSQL_DOMAIN/api/health
curl -fsS https://$TRUSTSQL_DOMAIN/api/ready
curl -fsS https://$TRUSTSQL_DOMAIN/api/metrics | head -n 40

# Run end-to-end production smoke test:
python3 scripts/smoke_test.py --base-url https://$TRUSTSQL_DOMAIN
```

Database ports (`postgres-app`, `postgres-demo`) are kept on internal Docker networks and are **not** published to the host network interface.

---

## 4. Observability & Monitoring

- **Structured Logs**: Every log line is single-line JSON with `timestamp`, `level`, `logger`, `request_id` (`X-Request-ID`), and automatic secret redaction.
- **Prometheus Metrics (`/api/metrics`)**:
  - `trustsql_http_requests_total` & `trustsql_http_request_duration_ms`
  - `trustsql_ask_queries_total{dialect, status}`
  - `trustsql_ask_stage_duration_ms_bucket{stage="retrieval|llm_generation|sql_validation|semantic_verification|query_execution|result_formatting"}`
  - `trustsql_db_pool_connections{state="pool_size|checked_in|checked_out|overflow"}`
  - `trustsql_worker_capacity`, `trustsql_worker_active`, and `trustsql_background_jobs_total{status}`
- **OpenTelemetry Tracing**: Emits `http.request` and `ask.<stage>` spans via `opentelemetry.sdk.trace.TracerProvider` (`backend/app/core/observability.py`).

---

## 5. Backup, Restore & Key Rotation

### PostgreSQL Backup & Restore
```bash
# Backup application database:
./scripts/backup_postgres.sh

# Test restore into a clean database:
gunzip -c backups/trustsql_app_<timestamp>.sql.gz | docker compose -f docker-compose.prod.yml exec -T postgres-app psql -U trustsql_app -d trustsql_app
```

### Rotating Secrets
- **`JWT_SECRET`**: Update `JWT_SECRET` in `.env.production` and restart `backend`; active user sessions will cleanly re-authenticate.
- **`ENCRYPTION_KEY`**: Fernet supports `MultiFernet([Fernet(new_key), Fernet(old_key)])` key rotation; decrypt and re-encrypt `data_sources.encrypted_dsn` rows before retiring the old key.
