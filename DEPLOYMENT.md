# TrustSQL Production Deployment Guide (Single VM)

> **Architecture Limit**: TrustSQL is designed for **single-instance deployment** (in-process bounded threadpool for uploads/evals and local persistent ChromaDB). Do not horizontally scale multiple backend replicas without externalizing vector storage and job state.

## 1. Prerequisites
- Linux VM (2+ vCPU, 4+ GB RAM recommended) with Docker & Docker Compose v2
- DNS `A` record pointing `$TRUSTSQL_DOMAIN` to the VM's public IP (ports `80` and `443` open)

## 2. Configure Production Environment
```bash
cp .env.production.example .env.production
# Generate Fernet key and JWT secret:
python3 -c "from cryptography.fernet import Fernet; print('ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
python3 -c "import secrets; print('JWT_SECRET=' + secrets.token_hex(32))"
```
Fill in `POSTGRES_APP_PASSWORD`, `APP_DB_URL`, `LLM_API_KEY`, `TRUSTSQL_DOMAIN`, `CORS_ORIGINS`, and `TRUSTED_HOSTS` in `.env.production`.

## 3. Start Database, Run Migrations, and Launch
```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
```
The `migrate` service runs `alembic upgrade head` before `backend` starts. The backend refuses to start if migrations are pending. Caddy automatically provisions TLS certificates for `$TRUSTSQL_DOMAIN`.

## 4. Verify Deployment
```bash
curl -fsS https://$TRUSTSQL_DOMAIN/api/health
curl -fsS https://$TRUSTSQL_DOMAIN/api/ready
python3 scripts/smoke_test.py --base-url https://$TRUSTSQL_DOMAIN
```
