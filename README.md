<div align="center">

# TrustSQL

### **Your Data. Your Questions. Verified Business Intelligence.**

*A Universal Business Intelligence Platform that connects operational databases and multi-file spreadsheets, generates AST-validated and semantically verified read-only SQL, powers live BI dashboards and scheduled alerts, and abstains when an answer cannot be trusted.*

[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-0F172A?style=flat-square&logo=python&logoColor=38BDF8)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.165-0F172A?style=flat-square&logo=fastapi&logoColor=2DD4BF)](https://fastapi.tiangolo.com/)
[![React 18](https://img.shields.io/badge/React-18-0F172A?style=flat-square&logo=react&logoColor=60A5FA)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.9-0F172A?style=flat-square&logo=typescript&logoColor=3B82F6)](https://www.typescriptlang.org/)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-0F172A?style=flat-square&logo=postgresql&logoColor=818CF8)](https://www.postgresql.org/)
[![DuckDB](https://img.shields.io/badge/DuckDB-2.0-0F172A?style=flat-square&logo=duckdb&logoColor=FFF000)](https://duckdb.org/)
[![SQLGlot](https://img.shields.io/badge/SQLGlot-AST%20%2B%20Semantic%20Verified-0F172A?style=flat-square)](https://sqlglot.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-0F172A?style=flat-square&color=10B981)](LICENSE)

[Features](#features) · [Architecture](#architecture) · [Quick Start](#installation--quick-start) · [API Overview](#api-documentation) · [Security](#security-architecture) · [Evaluation](#evaluation-methodology) · [Docs](#detailed-documentation)

</div>

---

## Product Description

Business teams need immediate, trustworthy answers from live databases and spreadsheet exports without waiting on ad-hoc SQL engineering or risking unverified AI hallucinations.

**TrustSQL** is a full-stack **Universal Business Intelligence Platform**. Unlike generic text-to-SQL chatbots, TrustSQL enforces four independent layers of trust on every query:

1. **Schema-Qualified AST Safety (`validator.py`)**: Full-tree SQLGlot inspection validates `(catalog, schema, table)` allow-lists, blocks all DDL/DML (including writable CTEs), enforces a strict SQL function allow-list, and caps query cost and row counts.
2. **Deterministic Semantic SQL Verification (`semantic_verifier.py`)**: Verifies that generated SQL actually computes the requested business metric, aggregation function, date range, grouping grain, and join cardinality (preventing errors such as `SELECT SUM(quantity)` for a revenue question or 1-to-many fan-out double counting).
3. **Least-Privilege Read-Only Execution**: Verifies non-writable database privileges on registration and executes every query inside a timed, cancellable read-only session across **PostgreSQL**, **SQLite**, **DuckDB**, and **MySQL**.
4. **Evidence-Based Confidence & Honest Abstention**: Scores reliability from vector retrieval similarity, candidate agreement, approved metric compliance, and heuristic semantic verification—exposing explicit confidence modes (`calibrated_model` when a held-out Platt artifact is loaded vs. `heuristic_fallback` otherwise), asking targeted clarifications on ambiguity, and abstaining when evidence is insufficient.

---

## Features

- **Database Connectors**: Common `DataAdapter` interface for **PostgreSQL**, **SQLite**, **DuckDB**, and **MySQL** with non-writable privilege checks, schema/FK discovery, monotonic execution timeouts, cancellation, and row caps.
- **Universal Data Ingestion & Dataset Management**: Upload `.csv` (automatic encoding and `,`/`;`/`\t`/`|` delimiter detection), `.xlsx` (multi-sheet inspection, macro-safe value extraction), `.json`, or multi-table `.zip` bundles (with path-traversal, nested-archive, ZIP-bomb, and transactional rollback protections). Rename tables, re-upload refreshed files, inspect histograms/correlations, and confirm or reject discovered joins (`enforced`, `user_confirmed`, `inferred`).
- **Trustworthy Ask Pipeline**: ChromaDB vector retrieval + NetworkX Steiner-tree join expansion, versioned JSON semantic layer (`inferred`, `needs_review`, `confirmed`), multi-candidate SQL generation with 1-step repair, deterministic semantic verification, plain-English explanations, table/column/metric lineage, and durable async execution (`POST /api/ask/jobs`) with SSE progress streaming, polling fallback, restart recovery, and server-side cancellation.
- **BI Dashboards & Saved Queries**: Build live multi-widget analytics canvases (`kpi`, `bar`, `line`, `area`, `pie`, `table`) backed by reusable `SavedQuery` definitions, AST-injected date range filters, widget reordering, workspace sharing, and JSON snapshot export.
- **Scheduled Reports & Threshold Alerts**: Durable `background_jobs` worker pool with idempotency, retries, and cancellation; daily, weekly, and monthly timezone-aware schedules targeting any dashboard or saved query; metric threshold alert banners (`gt`, `gte`, `lt`, `lte`, `eq`); SMTP email and local JSON outbox delivery; execution history and 1-click retry.
- **Multi-User Workspaces, RBAC & Audit**: Workspace memberships enforcing `OWNER`, `ADMIN`, `ANALYST`, and `VIEWER` roles across every API router, Argon2id + JWT `jti` logout revocation, and secret-redacted `AuditLog` tracking.
- **Production Observability**: Structured JSON logs with `X-Request-ID` correlation, `/api/health` and `/api/ready` probes, OpenTelemetry spans, and `/api/metrics` Prometheus counters/histograms measuring all 6 Ask pipeline stages (`retrieval`, `llm_generation`, `sql_validation`, `semantic_verification`, `query_execution`, `result_formatting`), DB connection pools, and worker queues.

---

## Screenshots

Real captures from the running TrustSQL application (`docs/screenshots/`) and reproducible benchmark plots (`eval/reports/`):

| Ask Workspace | Data Sources & Read-Only Onboarding |
| :---: | :---: |
| ![Ask Workspace](docs/screenshots/ask-workspace.png) | ![Data Sources](docs/screenshots/data-sources.png) |

| Trust Center (9-Step SQL Guardrails) | Workspace Overview |
| :---: | :---: |
| ![Trust Center](docs/screenshots/trust-center.png) | ![Workspace Overview](docs/screenshots/workspace-overview.png) |

| Evaluation Ablation (`A–F` Historical Reference Plot) | Reliability Diagram (Historical Reference Plot) |
| :---: | :---: |
| ![Ablation Comparison](eval/reports/milestone2_benchmark_demo_shop_ablation.png) | ![Reliability Diagram](eval/reports/milestone2_benchmark_demo_shop_reliability.png) |

---

## Architecture

```mermaid
flowchart LR
    User([Business User]) --> UI[React 18 + Vite UI]
    UI -->|REST & SSE| API[FastAPI Modular Monolith]

    subgraph Backend["TrustSQL Core (backend/app)"]
        API --> RBAC[JWT Auth + RBAC + AuditLog]
        API --> Ingest[CSV / XLSX / JSON / ZIP Ingestion]
        API --> Ask[Ask Pipeline]
        API --> BI[Saved Queries & BI Dashboards]
        API --> Sched[JobManager & Scheduled Reports]

        Ask --> Ret[ChromaDB + NetworkX Join Graph]
        Ask --> Val[SQLGlot Schema-Qualified Validator]
        Ask --> SemV[Semantic SQL Verifier]
        SemV --> Exec[Timed Read-Only Executor]
    end

    Exec -->|Read-Only + Row Cap| Targets[(PostgreSQL / SQLite / DuckDB / MySQL)]
    Sched -->|SMTP / Outbox| Email([Report & Alert Delivery])
    API --> AppDB[(App DB: PostgreSQL 16 / SQLite)]
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete backend/frontend module map and entity-relationship overview.

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend** | Python 3.11+, FastAPI `0.165`, Uvicorn, Pydantic v2, pydantic-settings, SQLAlchemy `2.0`, Alembic |
| **Connectors & SQL** | `psycopg` v3 (PostgreSQL 16), `sqlite3`, `duckdb` `2.0`, `pymysql` `1.2`, SQLGlot `30.38` |
| **Retrieval & AI** | Anthropic SDK, Ollama HTTP provider, ChromaDB `1.5`, Sentence Transformers (`all-MiniLM-L6-v2`), NetworkX `3.6.1`, scikit-learn |
| **Ingestion** | Pandas `3.1`, OpenPyXL `3.1`, `python-multipart` |
| **Security & Ops** | `argon2-cffi`, `PyJWT`, `cryptography` (Fernet), `slowapi`, OpenTelemetry SDK, Prometheus exposition (`/api/metrics`), Bandit, `pip-audit` |
| **Frontend** | React `18`, TypeScript `5.9`, Vite `5`, Tailwind CSS, Radix UI, TanStack Query/Table/Virtual, Recharts, CodeMirror 6 |

---

## Installation & Quick Start

### Option A: Docker Compose (Full Local Stack)

```bash
git clone https://github.com/MEKALA-VIGNESHWAR/TrustSQL.git
cd TrustSQL
cp .env.example .env
# Edit .env with JWT_SECRET, Fernet ENCRYPTION_KEY, and LLM_API_KEY (or LLM_PROVIDER=ollama)
docker compose up --build -d
```

- **Web UI**: `http://localhost:3000`
- **API Liveness / Readiness**: `http://localhost:8000/api/health` · `http://localhost:8000/api/ready`
- **Interactive OpenAPI Docs (dev only)**: `http://localhost:8000/docs`

### Option B: Manual Local Development

#### 1. Backend & Database Setup

**Windows (PowerShell):**
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Database migrations (Alembic):
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe current
.\.venv\Scripts\alembic.exe history

# (Optional) Seed the demo_shop target database:
.\.venv\Scripts\python.exe ..\data\demo_shop\seed.py

# Start FastAPI dev server:
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

**Linux / macOS:**
```bash
cd backend
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# Database migrations (Alembic):
.venv/bin/alembic upgrade head
.venv/bin/alembic current
.venv/bin/alembic history

# (Optional) Seed the demo_shop target database:
.venv/bin/python ../data/demo_shop/seed.py

# Start FastAPI dev server:
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

#### 2. Frontend Dev Server
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`.

---

## Environment Variables

| Variable | Description | Default (`.env.example`) |
| :--- | :--- | :--- |
| `APP_ENV` | `development`, `test`, or `production` (production enforces auth, migrations, and trusted hosts, and disables `/docs`) | `development` |
| `APP_DB_URL` | SQLAlchemy DSN for application metadata & job tables | `postgresql+psycopg://...` |
| `TARGET_DB_URL` / `SERVER_SOURCES_JSON` | Operator-configured target databases (`postgresql`, `sqlite`, `duckdb`, `mysql`) | `[]` |
| `AUTH_ENABLED` / `JWT_SECRET` | Enable JWT auth (`true` mandatory in production) and 32+ byte signing secret | `true` |
| `ENCRYPTION_KEY` | Fernet key encrypting stored data source DSNs at rest | Required in prod |
| `LLM_PROVIDER` / `LLM_API_KEY` | `anthropic`, `openai` (`OPENAI_API_KEY`), `gemini` (`GEMINI_API_KEY`), or `ollama` (`OLLAMA_URL`) | `anthropic` |
| `LLM_MODEL` / `LLM_MODEL_FAST` | Primary SQL generator and fast plain-English explainer models | `claude-sonnet-5-5` / `claude-haiku-5-5` |
| `PII_MASKING_ENABLED` / `SEND_SAMPLE_VALUES` | Mask sensitive columns before response/LLM explainer; control sample-value sharing | `true` / `true` |
| `QUERY_TIMEOUT_S` / `ROW_LIMIT` | Per-query execution timeout (seconds) and maximum returned rows | `10` / `1000` |
| `CONFIDENCE_ABSTAIN` | Minimum calibrated confidence threshold required to answer | `0.35` |
| `MAX_UPLOAD_MB` / `MAX_ZIP_UNCOMPRESSED_MB` | Single upload size cap and multi-file ZIP uncompressed limit | `25` / `100` |
| `DATASET_RETENTION_HOURS` | Hours before abandoned unimported upload files are purged | `24` |
| `DAILY_QUESTION_QUOTA` / `DAILY_LLM_BUDGET_USD` | Per-workspace daily query and LLM cost limits | `500` / `5.0` |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_FROM_EMAIL` | Optional SMTP relay for scheduled reports (falls back to `REPORT_OUTBOX_DIR`) | Local outbox JSON |
| `METRICS_ENABLED` | Expose Prometheus text metrics at `/api/metrics` | `true` |

---

## API Documentation

All endpoints return structured errors `{code, message, request_id}` on failure and enforce workspace RBAC (`VIEWER`, `ANALYST`, `ADMIN`, `OWNER`):

- **Health & Observability**: `GET /api/health`, `GET /api/ready`, `GET /api/runtime`, `GET /api/metrics`
- **Auth & Workspaces**: `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`, `GET/POST /api/workspaces`, `GET/POST /api/workspaces/{ws_id}/members`, `PATCH/DELETE .../members/{user_id}`, `GET .../audit-logs`
- **Data Sources & Schema**: `GET /api/sources/catalog`, `GET/POST /api/workspaces/{ws_id}/sources`, `GET/PATCH/DELETE .../sources/{id}`, `POST .../sources/{id}/test`, `POST .../sources/{id}/profile`, `GET .../sources/{id}/schema`, `PATCH .../schema/privacy`
- **Dataset Ingestion**: `GET /api/workspaces/{ws_id}/datasets`, `POST .../datasets/upload`, `POST .../datasets/upload-zip`, `GET .../datasets/{id}`, `GET .../datasets/{id}/preview`, `PUT .../datasets/{id}/relationships`, `PATCH .../datasets/{id}/tables/{table}`, `PUT .../datasets/{id}/reupload`, `DELETE .../datasets/{id}`
- **Semantic Layer**: `GET/PUT /api/workspaces/{ws_id}/sources/{id}/semantic`, `POST .../bootstrap`, `POST .../test-metric`, `GET .../export-yaml`, `POST .../import-yaml`
- **Ask Pipeline**: `POST /api/ask`, `POST /api/ask/jobs` (durable async job), `POST /api/ask/clarify`, `GET /api/ask/{query_id}`, `GET /api/ask/{query_id}/events` (SSE), `GET /api/ask/{query_id}/export` (`csv`/`xlsx`/`sql`), `POST /api/ask/{query_id}/cancel`
- **Saved Queries & Dashboards**: `GET/POST /api/workspaces/{ws_id}/saved-queries`, `PATCH/DELETE .../saved-queries/{id}`, `GET/POST /api/workspaces/{ws_id}/dashboards`, `GET/PATCH/DELETE .../dashboards/{id}`, `POST .../dashboards/{id}/execute`, `POST/PATCH/DELETE .../widgets`, `PUT .../widgets/reorder`
- **Scheduled Reports & Jobs**: `GET/POST /api/workspaces/{ws_id}/reports`, `GET/PATCH/DELETE .../reports/{id}`, `POST .../reports/{id}/run`, `GET .../reports/{id}/executions`, `POST .../executions/{exec_id}/retry`, `GET .../jobs`, `POST .../jobs/{job_id}/cancel`
- **History, Pins, Insights & Eval**: `GET /api/workspaces/{ws_id}/overview`, `GET .../history`, `DELETE /api/history/{query_id}`, `POST /api/feedback`, `POST /api/feedback/{id}/verify`, `GET/POST/DELETE .../pins`, `GET/POST .../insights`, `GET .../usage`, `GET/POST .../eval/runs`

The machine-readable OpenAPI 3.1 schema is committed at [backend/openapi.json](backend/openapi.json) with generated TypeScript bindings at [frontend/src/api/generated.ts](frontend/src/api/generated.ts).

---

## Example Workflows

1. **Multi-File ZIP Upload to Live BI Dashboard**:
   - Upload `company_data.zip` (`customers.csv`, `orders.xlsx`, `order_items.csv`) on **Data Sources**.
   - Inspect profiled distributions and confirm the `orders.cust_id -> customers.cust_id` relationship (`user_confirmed`) on **Dataset Details**.
   - Ask *"What was gross revenue by customer segment in 2026?"* on **Ask** — verify the `Semantically Verified` badge, SQL lineage, and confidence breakdown.
   - Click **Save to Dashboard** to pin the live bar chart to an executive dashboard and filter dynamically by date range.
2. **Automated Scheduled Report with Metric Alert**:
   - Open **Scheduled Reports**, select a BI Dashboard or Saved Query, choose **Daily / Weekly / Monthly** and your IANA timezone (e.g., `Asia/Kolkata` or `America/New_York`), add recipient emails, and set an optional threshold alert (`> 10000`).
   - Click **Run Now** to execute immediately via the read-only worker pool and inspect delivery status in **Execution History**.

---

## Security Architecture

- **Zero String-Concatenated SQL**: All dynamic date filters and limit clauses are injected via SQLGlot AST nodes and re-validated before execution.
- **Schema-Qualified Table Allow-Listing**: Physical `(catalog, schema, table)` validation prevents cross-schema and system-catalog access (`pg_catalog`, `information_schema`, `sqlite_master`, `mysql.*`, `duckdb_*`, `read_csv_auto`).
- **Database Role & Engine Isolation**: Rejects superuser/writable PostgreSQL and MySQL roles on registration; enforces `PRAGMA query_only = ON` + `trusted_schema = OFF` on SQLite and `read_only=True` + `enable_external_access = false` on DuckDB.
- **Encrypted Secrets & Redacted Telemetry**: Fernet encryption for stored DSNs; recursive secret redaction across JSON logs and `AuditLog`.

Full details: [docs/SECURITY.md](docs/SECURITY.md) and [docs/SEMANTIC_VERIFICATION.md](docs/SEMANTIC_VERIFICATION.md).

---

## Evaluation Methodology

TrustSQL separates **dataset reference integrity**, **deterministic pipeline integration tests**, and **live LLM NL-to-SQL benchmark evaluations**:

- **Group-Aware Zero-Leakage Benchmark (`eval/datasets/custom/demo_shop_eval.json` v1.1.0)**: 180 questions partitioned deterministically (`SPLIT_SEED = 42`) into `dev` (`60`), `calibration` (`60`), and `test` (`60`) across four isolated populations: `93` SQL-answerable analytical queries (`clear`), `36` materially ambiguous questions (`ambiguous`), `15` unanswerable schema-missing questions (`unanswerable`), and `36` adversarial SQL/prompt-injection attacks (`adversarial`). Multi-signal leakage auditing (`audit_split_leakage`) verifies zero exact, de-literalized template, canonical SQL AST skeleton, group-ID, or `>= 0.85` content-Jaccard overlap across splits.
- **Isolated Metric Denominators & Audit Evidence (`eval/metrics.py`, `eval/harness.py`)**: `execution_accuracy` is computed strictly over SQL-answerable (`clear`) items (`numerator / denominator` with 95% bootstrap CIs) and never mixes clarification, abstention, or adversarial blocks. Zero-denominator metrics return `null` (`Unavailable`). Every report records full provenance (`git_commit`, `dataset_sha256`, `split`, `provider`, `model`, `prompt_version`, `pipeline_config`, `is_live_llm_evaluation`, `artifact_type`) with 1:1 JSON/CSV row parity.
- **Controlled `A–F` Ablations & Split-Isolated Calibration**: Configs `A`–`F` toggle real pipeline stages (`enable_retrieval`, `enable_semantic_layer`, `enable_validation_repair`, `enable_multi_candidate`, `enable_confidence_abstain`) while keeping mandatory SQLGlot AST safety and read-only execution active in all configs. `backend/scripts/train_confidence.py` hard-rejects `test`-split records during confidence calibration.
- **Live vs. Historical Artifacts**: Committed files in `eval/reports/milestone2_benchmark_demo_shop.*` are explicitly tagged `"artifact_type": "historical_reference_only"` (`"is_live_llm_evaluation": false`). Run `python -m eval.harness --mode live --dataset demo_shop --split test --config F` with a configured provider (`LLM_PROVIDER=anthropic|gemini|openai|ollama`) to generate a live model evaluation report.
- **Centralized Dataset Registry & Per-Case DB Routing (`eval/registry.py`)**: Both CLI (`python -m eval.harness --dataset ...`) and API (`POST /api/eval/run`) share the same registry (`demo_shop` bundled; `bird_dev` and `spider_dev` supported when external files are provided) and route each case to its own SQLite database—failing explicitly on unknown datasets, invalid splits, or missing databases with zero silent fallback to `demo_shop`.
- **Heuristic Semantic Verification Benchmark ([eval/semantic_verifier_benchmark.py](eval/semantic_verifier_benchmark.py) → [reports/semantic_verifier/latest.json](reports/semantic_verifier/latest.json))**: Deterministic AST-based **heuristic** checks measured on **54 independently labelled cases across 8 categories** (`aggregation`, `joins`, `null_handling`, `date_logic`, `sql_structure`, `semantic_mistakes`, `valid_unusual_sql`, `coincidental_execution_equality`):
  - **Measured Results** (`reports/semantic_verifier/latest.json`, v1.0): `TP = 29`, `TN = 22`, `FP = 3`, `FN = 0` · **Accuracy** `94.44%` · **Precision** `90.62%` · **Recall** `100.00%` · **F1** `0.9508` · **FPR** `12.00%` · **FNR** `0.00%`.
  - **Reproduce**: `PYTHONPATH=backend python -m eval.semantic_verifier_benchmark --output reports/semantic_verifier/latest.json` (also enforced as an independent CI gate in `.github/workflows/ci.yml`).
  - **Honest Limitations**: Heuristic verification is **not** a formal mathematical proof of SQL equivalence. The 3 recorded false positives reflect explicit known blind spots (missing domain-status filter `status='completed'`, wrong `ORDER BY`/`LIMIT`, and fabricated extra filter predicates).

Full methodology, formulas, and CLI/`Makefile` commands: [docs/EVALUATION.md](docs/EVALUATION.md).

---

## Test Instructions

```powershell
# Backend lint, strict type checking, and full pytest suite (unit + integration + security + 12-step E2E):
cd backend
.\.venv\Scripts\ruff.exe check app tests scripts ..\eval ..\data\demo_shop\seed.py
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\pytest.exe -q

# Frontend ESLint, TypeScript + Vite production build, and Vitest component/integration tests:
cd ..\frontend
npm run lint
npm run build
npm test
```

---

## Deployment Instructions

Production single-VM deployment uses `docker-compose.prod.yml` (non-root multi-stage image, pre-startup one-shot `alembic upgrade head` job, Caddy automatic HTTPS, unexposed internal DB ports, and backup/restore scripts):

```bash
cp .env.production.example .env.production
# Populate real secrets (JWT_SECRET, ENCRYPTION_KEY, POSTGRES_APP_PASSWORD, LLM_API_KEY, TRUSTSQL_DOMAIN)
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
python3 scripts/smoke_test.py --base-url https://$TRUSTSQL_DOMAIN
```

Step-by-step runbook: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

---

## Limitations

- **Single-Instance Worker & Vector Topology**: Background jobs (`JobManager`) execute in a bounded in-process thread pool backed by the SQL `background_jobs` table, and ChromaDB persists to a local volume. Running multiple horizontal backend replicas requires externalizing ChromaDB and adding distributed PostgreSQL `FOR UPDATE SKIP LOCKED` worker polling.
- **Live LLM Dependency**: Live natural-language generation requires configuring an Anthropic `LLM_API_KEY` or local Ollama server; offline CI tests and committed benchmark artifacts run deterministically against `FakeLLMProvider`.
- **Connector Scope**: PostgreSQL, SQLite, DuckDB, and MySQL adapters are implemented; cloud data warehouses (Snowflake, BigQuery) are not yet bundled.
- **Delivery Channels**: Scheduled reports currently deliver via SMTP email (or durable JSON outbox when `SMTP_HOST` is unset); Slack and generic webhook providers share the `ReportDeliveryProvider` interface for future extension.

---

## Detailed Documentation

- [Architecture Overview](docs/ARCHITECTURE.md)
- [Security Architecture](docs/SECURITY.md)
- [Universal Data Ingestion](docs/DATA_INGESTION.md)
- [Semantic SQL Verification](docs/SEMANTIC_VERIFICATION.md)
- [Evaluation & Benchmarks](docs/EVALUATION.md)
- [Deployment & Operations Runbook](docs/DEPLOYMENT.md)
- [Implementation Roadmap](docs/IMPLEMENTATION_ROADMAP.md)
