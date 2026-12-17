<div align="center">

# TrustSQL

**A Universal Business Intelligence Platform powered by Natural Language and AI**

Ask plain-English questions against PostgreSQL databases or uploaded CSV, Excel, JSON, and ZIP datasets—backed by AST-level SQL safety validation, a versioned semantic layer, calibrated confidence scoring, and read-only execution.

[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 18](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![SQLGlot](https://img.shields.io/badge/SQLGlot-AST%20Validated-1E293B)](https://sqlglot.com/)

</div>

---

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Architecture](#architecture)
- [Technology Stack](#technology-stack)
- [Installation & Setup](#installation--setup)
- [Screenshots & Demo](#screenshots--demo)
- [Example Usage](#example-usage)
- [Security & Reliability](#security--reliability)
- [Evaluation Harness](#evaluation-harness)
- [Project Structure](#project-structure)
- [Roadmap](#roadmap)
- [Contributing](#contributing)

---

## Overview

Non-technical business owners and analysts often depend on engineering teams or rigid BI dashboards to answer ad-hoc operational questions. Writing SQL manually requires knowing abbreviated table names, join keys, status codes, soft-delete flags, and business metric formulas.

**TrustSQL** bridges this gap by turning plain-English questions into **validated, read-only SQL queries** executed against real data—never fabricated numbers.

### What Makes TrustSQL Different from Ordinary Text-to-SQL Tools

- **Safety before execution:** Every generated query is parsed into a full SQLGlot Abstract Syntax Tree (AST) and checked for forbidden DML/DDL statements, dangerous functions, system-catalog access, cartesian joins, and execution cost before touching the database.
- **Strict read-only isolation:** Queries execute inside read-only transactions with statement timeouts, a 1,000-row cap, and verified read-only database roles.
- **Semantic business layer:** Metrics (such as revenue, refunds, or active customers) and table joins are stored in a versioned, workspace-scoped semantic layer that distinguishes `inferred`, `needs_review`, and `confirmed` definitions.
- **Calibrated confidence & abstention:** Instead of relying on arbitrary LLM self-reported percentages, TrustSQL computes confidence from measurable pipeline signals (candidate agreement, AST validation, semantic metric usage, retrieval scores, and sanity checks) and abstains when certainty is below threshold.
- **Instant file analytics:** Uploading a CSV, Excel workbook, or multi-file ZIP archive automatically profiles data quality, computes statistical and categorical analytics, detects cross-file relationships, and stages the data into an isolated queryable source.

---

## Key Features

### Implemented

| Capability | Details |
| :--- | :--- |
| **Natural Language to SQL Pipeline** | Multi-stage pipeline with ambiguity analysis, candidate SQL generation (temperature `0` fast path + multi-candidate ranking), single-attempt structured SQL repair, server-side headline composition, deterministic chart hints (`kpi`, `line`, `bar`, `table`), and SSE stage streaming. |
| **Database Connectivity** | Adapter interface supporting **PostgreSQL** and **SQLite** with connection pooling, statement timeouts, schema version hashing, and server-configured source registration with read-only role verification. |
| **CSV, Excel, JSON & ZIP Uploads** | Magic-byte content sniffing, ZIP-bomb and path-traversal protection, spreadsheet formula-injection neutralization, chunked streaming analytics for large CSVs, multi-file ZIP extraction, automatic cross-file relationship detection, and user confirmation of detected joins. |
| **Dataset Profiling & Analytics** | Automatic overview (rows, columns, file size, duplicates, nulls, unique counts), numeric statistics (min, max, mean, median, std dev, IQR outliers, histograms), categorical value frequencies, Pearson correlation matrices, and searchable/paginated data previews. |
| **Semantic Layer** | Database-backed versioned definitions (`inferred`, `needs_review`, `confirmed`), synonym/term matching, live metric testing through the SQL validator, and YAML import/export. |
| **Retrieval & Join Path Discovery** | Persistent **ChromaDB** collections (`schema_items`, `column_values`, `verified_examples`) paired with **NetworkX** shortest-path join discovery over enforced keys and approved semantic joins. |
| **SQL Safety & Execution Guardrails** | Full-tree SQLGlot AST traversal, function allow-listing, system-catalog blocking, PostgreSQL `EXPLAIN (FORMAT JSON)` cost check, read-only transaction enforcement, and post-execution sanity checks. |
| **Calibrated Confidence** | 8-feature scoring pipeline supporting rule-based fallback and trained logistic regression / Platt-scaled calibration artifacts (`backend/scripts/train_confidence.py`), plus ECE and Brier metrics. |
| **Workspaces, Auth & Metering** | Argon2 password hashing, short-lived JWTs (with optional `AUTH_ENABLED=false` local dev mode), workspace ownership isolation on every query path, login/global rate limiting, query history, pinned KPIs, and daily question/LLM budget quotas. |
| **Reproducible Evaluation Harness** | Offline ablation pipeline across configurations `A–F` with custom `demo_shop` (`110` clear/ambiguous/adversarial pairs), Spider/BIRD loaders, adversarial security suite, and JSON/CSV/PNG report generation. |

### Partially Implemented / Environment-Dependent

- **Live LLM Providers:** Both **Anthropic** (`anthropic` SDK) and **Ollama** providers are implemented behind a unified interface. Running live natural-language queries requires configuring a valid `LLM_API_KEY` (Anthropic) or running a local Ollama instance; unit and integration tests run deterministically with `FakeLLM`.
- **External Benchmark Datasets:** Loaders for **BIRD Dev** and **Spider Dev** are implemented; users must supply the benchmark files locally under `eval/datasets/bird_dev/` and `eval/datasets/spider_dev/`.
- **Production Deployment Stack:** `docker-compose.prod.yml`, `Caddyfile`, `scripts/backup_pg.sh`, `scripts/restore_pg.sh`, and `DEPLOYMENT.md` are included for single-VM production deployment; live TLS/domain verification depends on the target host environment.

### Planned / Future Work

- Multi-tenant horizontal scaling beyond single-instance deployment (currently single-instance with bounded thread-pool background jobs).
- Additional database dialect adapters (e.g., MySQL, DuckDB, Snowflake, BigQuery).
- Automated scheduled dataset refresh and recurring insight alerts.

---

## Architecture

TrustSQL separates API orchestration, retrieval, LLM inference, AST validation, and read-only execution into distinct layers:

```mermaid
flowchart LR
    U[Business User / Browser] --> FE[React 18 + Vite UI]
    FE -->|REST & SSE| API[FastAPI Backend]

    subgraph Core["TrustSQL Backend (backend/app)"]
        API --> AUTH[Auth & Workspace Isolation]
        API --> UP[Upload, Profiling & ZIP Staging]
        API --> SEM[Semantic Layer]
        API --> PIPE[Ask Pipeline]

        PIPE --> RET[ChromaDB + NetworkX Retrieval]
        PIPE --> LLM[LLM Provider: Anthropic / Ollama]
        PIPE --> VAL[SQLGlot AST Validator & Cost Guard]
        VAL --> EXEC[Read-Only Executor]
        EXEC --> CONF[Calibrated Confidence & Explainer]
    end

    EXEC -->|Read-Only Role + Timeout| TDB[(Target PostgreSQL / SQLite / Staged DBs)]
    API --> ADB[(App DB: PostgreSQL 16 / SQLite)]
```

### How a Question Becomes a Verified Answer

1. **Authenticate & Scope:** The backend verifies the JWT (or local dev user when `AUTH_ENABLED=false`) and confirms the caller owns the target workspace and data source.
2. **Analyze & Retrieve:** The analyzer checks for material ambiguity, while ChromaDB + NetworkX retrieve relevant tables, low-cardinality column values, verified SQL examples, and valid join paths.
3. **Generate SQL:** The configured LLM provider generates structured SQL candidates using versioned prompts in `backend/app/llm/prompts.py` with the active SQL dialect (`postgresql` or `sqlite`).
4. **Validate AST & Cost:** `validator.py` walks the entire SQLGlot syntax tree, enforces `SELECT`-only operations, checks the function allow-list, blocks system catalogs and cartesian joins, appends `LIMIT` when missing, and runs `EXPLAIN (FORMAT JSON)` cost estimation on PostgreSQL.
5. **Execute Safely:** `executor.py` runs the validated query inside a read-only transaction with `SET LOCAL statement_timeout` and a 1,000-row cap, then performs post-execution sanity checks.
6. **Explain & Score:** The explainer summarizes actual returned rows, deterministic rules select the `chart_hint`, confidence is computed from measurable pipeline signals, and the full trace is persisted to query history.

---

## Technology Stack

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Backend API** | Python 3.11, FastAPI `0.165`, Uvicorn, Pydantic v2 | Sync/async REST endpoints, SSE streaming, request/response validation |
| **Persistence & Migrations** | SQLAlchemy `2.0`, psycopg `3`, Alembic | App state, workspaces, semantic versions, query logs, schema migrations |
| **SQL Parsing & Safety** | SQLGlot `30.38` | Full-AST SQL validation, dialect transpilation, identifier & lineage extraction |
| **Retrieval & Embeddings** | ChromaDB `1.5`, Sentence Transformers (`all-MiniLM-L6-v2`), NetworkX | Vector search over schema/values/examples and shortest-path join discovery |
| **Data Processing** | Pandas `3.1`, OpenPyXL `3.1`, NumPy, scikit-learn | CSV/XLSX/JSON parsing, chunked analytics, confidence calibration |
| **LLM Providers** | Anthropic SDK `2.18`, Ollama (HTTP), Tenacity | Structured JSON SQL generation, retries, token/cost accounting |
| **Security** | Argon2-cffi, PyJWT, Cryptography (Fernet), SlowAPI | Password hashing, JWT auth, encrypted DSNs, rate limiting |
| **Frontend** | React `18`, TypeScript `5.9`, Vite `5`, Tailwind CSS, shadcn/ui, TanStack Query & Table, Recharts, CodeMirror | Interactive Ask UI, SQL viewer, Data Explorer, Dataset Details, Semantic Layer, Eval dashboard |
| **Testing & Quality** | Pytest, Ruff, Mypy, Bandit, pip-audit, Vitest, Playwright, GitHub Actions | Unit/integration/e2e tests, static security analysis, OpenAPI type generation |
| **Infrastructure** | Docker, Docker Compose, PostgreSQL `16`, Nginx, Caddy | Local multi-service stack and single-VM production deployment with TLS |

---

## Installation & Setup

### Prerequisites

- **Docker & Docker Compose** (recommended for full PostgreSQL stack), **or**
- **Python 3.11+** and **Node.js 20+ / npm** for local manual development.
- An **Anthropic API key** (`LLM_API_KEY`) or a running **Ollama** instance (`OLLAMA_URL`) for live SQL generation.

### 1. Clone and Configure Environment

```bash
git clone <repository-url>
cd TrustSql
cp .env.example .env
```

Edit `.env` and replace placeholder secrets before starting:
- `LLM_API_KEY` (or set `LLM_PROVIDER=ollama` and `OLLAMA_URL=http://localhost:11434`)
- `JWT_SECRET` (random 256-bit secret)
- `ENCRYPTION_KEY` (valid 32-byte URL-safe base64 Fernet key)
- `APP_DB_URL` and `TARGET_DB_URL` passwords if using Docker PostgreSQL

> **Note:** In `APP_ENV=production`, the backend refuses to start if `AUTH_ENABLED=false` or if Alembic migrations are pending (`ENFORCE_MIGRATIONS=true`).

### 2. Docker Compose Setup (Recommended)

Start PostgreSQL (`postgres-app` on `5432`, `postgres-demo` on `5433`), FastAPI backend (`8000`), and Nginx frontend (`3000`):

```bash
docker compose up --build -d
```

Seed the `demo_shop` target database:

```bash
python -m venv backend/.venv
# Windows PowerShell:
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
backend\.venv\Scripts\python.exe data\demo_shop\seed.py
```

Access the app:
- **Frontend UI:** `http://localhost:3000`
- **Backend Health:** `http://localhost:8000/api/health`
- **API Docs (non-production):** `http://localhost:8000/docs`

For single-VM production deployment with Caddy TLS and one-shot migrations, see [DEPLOYMENT.md](DEPLOYMENT.md) and `docker-compose.prod.yml`.

### 3. Manual Local Setup (Backend + Frontend)

#### Backend (Windows PowerShell)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

#### Backend (Linux / macOS)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

#### Frontend

```bash
cd frontend
npm install
npm run dev
```

In local Vite dev mode, the UI runs at `http://localhost:5173` and proxies `/api` requests to `http://127.0.0.1:8000`.

### 4. Running Tests & Linters

```powershell
# Backend (from backend/)
.\.venv\Scripts\ruff.exe check app tests ..\data\demo_shop\seed.py
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\pytest.exe -v

# Frontend (from frontend/)
npm run lint
npm test
npm run build
```

---

## Screenshots & Demo

> No UI screenshots are currently committed under `docs/screenshots/`. Add captures there as you prepare release documentation.

| Section | Description | Asset Location |
| :--- | :--- | :--- |
| **Overview Dashboard** | Workspace KPIs, pinned queries, and recent activity | `docs/screenshots/overview-dashboard.png` *(placeholder)* |
| **Dataset Upload & Profiling** | Single-file CSV/XLSX upload, ZIP relationship mapping, and data quality profile | `docs/screenshots/dataset-upload-profiling.png` *(placeholder)* |
| **Dataset Details & Charts** | Numeric histograms, categorical bar charts, Pearson correlation heatmap, and searchable preview | `docs/screenshots/dataset-details-analytics.png` *(placeholder)* |
| **Natural-Language Query UI** | Stage stepper (`understanding → retrieving → generating → validating → executing`), answer card, and confidence chip | `docs/screenshots/ask-pipeline.png` *(placeholder)* |
| **SQL Generation & Explanation** | Syntax-highlighted SQL viewer, plain-English explanation steps, and lineage drawer | `docs/screenshots/sql-explanation-drawer.png` *(placeholder)* |

Committed evaluation chart outputs are available in `eval/reports/` (`b15_final_demo_shop_ablation.png` and `b15_final_demo_shop_reliability.png`).

---

## Example Usage

### Example 1: Querying a Connected PostgreSQL Source (`demo_shop`)

*Illustrative example against `data/demo_shop/schema.sql`:*

**Question:**
> "What is our net revenue by product category for active products?"

**Representative Validated SQL:**
```sql
SELECT
  c.cat_nm AS category_name,
  SUM(od.qty * od.unit_prc) - COALESCE(SUM(r.rf_amt), 0) AS net_revenue
FROM ord_dtl AS od
INNER JOIN ord_hdr AS oh ON od.ord_id = oh.ord_id
INNER JOIN prod_mst AS p ON od.prod_id = p.prod_id
INNER JOIN cat_mst AS c ON p.cat_id = c.cat_id
LEFT JOIN refund_txn AS r ON oh.ord_id = r.ord_id
WHERE p.is_del = FALSE
GROUP BY c.cat_nm
ORDER BY net_revenue DESC
LIMIT 1000;
```

**What TrustSQL Returns:**
- Server-composed headline from actual returned rows
- Tabular results + deterministic `bar` chart hint
- Calibrated confidence chip (`high` / `medium` / `low`) with contributing factors
- Plain-English explanation and table/column lineage

### Example 2: Uploading & Analyzing a CSV or ZIP Bundle

1. Open **Data Sources → File Upload**.
2. Upload a `.csv`, `.xlsx`, `.json`, or multi-file `.zip` archive (up to `25 MB` by default).
3. TrustSQL profiles columns, computes histograms/correlations/frequencies, detects cross-file relationships (for ZIPs), and registers an isolated read-only source.
4. Open **Dataset Details** (`/datasets/:datasetId`) to inspect statistics and preview rows, or switch to **Ask** (`/ask`) to query the uploaded table in plain English.

---

## Security & Reliability

TrustSQL treats user prompts, database cell values, uploaded files, and LLM output as **untrusted input**:

- **AST-Level SQL Validation (`backend/app/core/validator.py`):** Walks the entire SQLGlot syntax tree (`find_all`) to reject `Insert`, `Update`, `Delete`, `Merge`, `Drop`, `Alter`, `Create`, `TruncateTable`, `Grant`, `Copy`, `Command`, and transaction-control nodes anywhere in the query—including inside CTEs and subqueries.
- **Function Allow-List & Catalog Blocking:** Only explicitly allow-listed SQL functions are permitted; dangerous functions (`pg_sleep`, `pg_read_file`, `dblink`, `lo_import`, `load_extension`, etc.) and system catalogs (`pg_catalog`, `information_schema`, `sqlite_master`, etc.) are blocked.
- **Read-Only Execution & Resource Caps (`backend/app/core/executor.py`):** Every query runs via a verified read-only role inside a read-only transaction with `SET LOCAL statement_timeout` (`QUERY_TIMEOUT_S`, default `10s`), `LIMIT` enforcement (`ROW_LIMIT`, default `1000`), and PostgreSQL `EXPLAIN` cost thresholds.
- **Credential & Secret Protection:** Stored data-source DSNs are encrypted with **Fernet** (`ENCRYPTION_KEY`) and never returned by API responses or written to structured logs.
- **Upload Hardening (`backend/app/core/uploads.py`, `zip_bundle.py`):** Enforces extension + magic-byte checks, max upload size, uncompressed ZIP size and file-count limits, path-traversal/symlink rejection, and formula-injection sanitization.
- **Access Control & Abuse Prevention:** Argon2 password hashing, JWT authentication, per-workspace ownership dependencies on all workspace-scoped routes, SlowAPI rate limiting, CORS allow-listing, max request size enforcement, and OpenAPI docs disabled in `production`.

---

## Evaluation Harness

TrustSQL includes an offline evaluation framework in `eval/` supporting custom (`demo_shop`), BIRD Dev, and Spider Dev benchmarks:

```bash
# From repository root (see Makefile)
cd backend
.venv/Scripts/python.exe -c "import sys; sys.path.insert(0, '..'); from pathlib import Path; from eval.harness import load_demo_shop_dataset, run_configs_a_to_f; items = load_demo_shop_dataset(Path('../eval/datasets/custom/demo_shop_eval.json')); print(run_configs_a_to_f(items)['F'])"
```

- **Datasets:** Never mixed in reports; `eval/datasets/custom/demo_shop_eval.json` contains `110` pairs (`50` clear, `30` ambiguous, `30` adversarial) split into `dev`, `calibration`, and `test`.
- **Ablation Configs (`A–F`):** Measure execution accuracy, confident-wrong rate, abstain rate, clarification/false-clarification rates, unsafe-blocked rate, latency, cost, ECE, and Brier score with bootstrap confidence intervals.

---

## Project Structure

```text
TrustSql/
├── .github/workflows/       # GitHub Actions CI (ruff, mypy, pytest, bandit, pip-audit, frontend build)
├── backend/
│   ├── app/
│   │   ├── api/             # FastAPI routers (ask, auth, workspaces, sources, schema, semantic, uploads, eval, feedback, health)
│   │   ├── core/            # Pipeline, SQLGlot validator, executor, profiler, analytics, ZIP handler, retrieval, confidence
│   │   ├── db/              # SQLAlchemy models, PostgreSQL/SQLite adapters, Alembic migrations
│   │   ├── llm/             # Provider abstraction (Anthropic, Ollama, FakeLLM) & versioned prompts
│   │   └── schemas/         # Pydantic v2 request/response contracts
│   ├── scripts/             # Confidence calibration training script
│   ├── tests/               # Backend unit, integration, security, and adversarial test suites
│   ├── Dockerfile
│   ├── openapi.json         # Exported OpenAPI schema
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/             # Typed API clients & OpenAPI-generated TypeScript definitions
│   │   ├── components/      # Ask thread, SQL viewer, result table, charts, UI primitives
│   │   └── pages/           # Ask, Overview, Data Sources, Dataset Details, Data Explorer, Semantic Layer, Insights, History, Trust Center, Eval, Settings
│   ├── e2e/                 # Playwright end-to-end tests
│   └── package.json
├── data/
│   ├── demo_shop/           # Sample PostgreSQL schema, read-only role init SQL, and deterministic seed script
│   └── semantic/            # Semantic layer YAML artifacts
├── eval/                    # Evaluation harness, ablation runner, adversarial corpus, datasets, and reports
├── docs/                    # Runbook (`RUNBOOK.md`), reports, and screenshot directory
├── scripts/                 # Production backup/restore (`backup_pg.sh`, `restore_pg.sh`), smoke test, and load test scripts
├── docker-compose.yml       # Local development multi-container stack
├── docker-compose.prod.yml  # Production deployment stack with Caddy TLS & migration job
├── DEPLOYMENT.md            # Step-by-step single-VM production deployment guide
└── Makefile                 # Convenience targets (`seed`, `migrate`, `test`, `eval`)
```

---

## Roadmap

- [x] **Core Backend & Safety Engine:** FastAPI app, Argon2/JWT auth, workspace isolation, PostgreSQL/SQLite adapters, SQLGlot AST validator, read-only executor, and calibrated confidence scoring.
- [x] **Data Ingestion & Analytics:** Single-file CSV/XLSX/JSON upload, automatic dataset profiling & visualizations, large-CSV chunked streaming, and secure multi-file ZIP upload with relationship detection.
- [x] **Semantic & Retrieval Layer:** Versioned semantic definitions, YAML import/export, ChromaDB vector collections, and NetworkX join-path resolution.
- [x] **Frontend & Evaluation:** React 18 UI integrated with live APIs, Dataset Details page, and reproducible `A–F` evaluation harness.
- [ ] **Additional SQL Dialects:** Adapters for MySQL, DuckDB, Snowflake, and BigQuery.
- [ ] **Multi-Instance Scaling:** Externalize background job queue and vector store for multi-replica deployments.
- [ ] **Scheduled Insights:** Automated recurring anomaly and period-over-period monitoring alerts.

---

## Contributing

Contributions are welcome. To keep changes aligned with project standards:

1. Create a feature branch from the active development branch.
2. Keep changes focused and accompanied by tests (`backend/tests/` or `frontend/src/**/*.test.*`).
3. Ensure backend checks (`ruff`, `mypy`, `pytest`) and frontend checks (`npm run lint`, `npm test`, `npm run build`) pass before opening a pull request.
4. Never commit `.env` files, API keys, database credentials, or user data.

> **License:** No `LICENSE` file is currently present in the repository root. Check with the repository maintainer before redistributing or deploying externally.
