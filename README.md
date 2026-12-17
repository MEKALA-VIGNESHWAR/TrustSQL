<div align="center">

# TrustSQL

### **Your Data. Your Questions. Instant Insights.**

*A Universal Business Intelligence Platform that turns plain-English questions into AST-validated, read-only SQL across PostgreSQL databases and uploaded CSV, Excel, JSON, and ZIP datasets.*

[![Python 3.11](https://img.shields.io/badge/Python-3.11-0F172A?style=flat-square&logo=python&logoColor=38BDF8)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.165-0F172A?style=flat-square&logo=fastapi&logoColor=2DD4BF)](https://fastapi.tiangolo.com/)
[![React 18](https://img.shields.io/badge/React-18-0F172A?style=flat-square&logo=react&logoColor=60A5FA)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.9-0F172A?style=flat-square&logo=typescript&logoColor=3B82F6)](https://www.typescriptlang.org/)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-0F172A?style=flat-square&logo=postgresql&logoColor=818CF8)](https://www.postgresql.org/)
[![SQLGlot](https://img.shields.io/badge/SQLGlot-AST%20Validated-0F172A?style=flat-square)](https://sqlglot.com/)

[Features](#core-features) · [Architecture](#system-architecture) · [Quick Start](#quick-start) · [Screenshots](#screenshots--visual-walkthrough) · [Documentation](#technical-documentation)

---

> **Hero Visual Placeholder** — `docs/screenshots/hero-ask-workspace.png`  
> *(Add a full-width screenshot or GIF of the TrustSQL Ask workspace showing a natural-language question, SQL viewer, confidence badge, and chart output.)*

</div>

---

## Why TrustSQL?

Business teams need fast answers from live operational data, yet traditional BI tools require rigid pre-built dashboards and raw SQL requires knowing abbreviated schemas, join paths, status codes, and business metric formulas.

**TrustSQL** is built as a **Universal Business Intelligence Platform** where non-technical users connect a database or upload spreadsheets and ask questions in plain English—without sacrificing security or analytical rigor.

Unlike generic text-to-SQL wrappers that execute unverified model output or fabricate answers:

- **Every query is AST-validated before execution** using SQLGlot's full syntax-tree inspection.
- **Every query runs strictly read-only** inside a timed, row-capped transaction with verified read-only database roles.
- **Every metric is grounded in a versioned semantic layer** that separates `inferred` drafts from `confirmed` business definitions.
- **Every answer carries calibrated confidence** computed from measurable pipeline signals—and abstains when certainty is too low.

---

## Core Features

### Natural-Language SQL Workflow
- **Ambiguity-first analysis:** Detects material ambiguity before generation and triggers targeted clarification when no approved default exists.
- **Multi-candidate generation & repair:** Generates temperature-`0` structured SQL first, fans out to concurrent candidates when needed, ranks by schema/semantic compliance, and runs a single bounded repair attempt on failure.
- **Real-time streaming & persistence:** Streams pipeline stages (`understanding` → `retrieving` → `generating` → `validating` → `executing`) over SSE while persisting query state and history.

### Dataset Upload & Instant Analytics
- **Single-file & multi-file ingestion:** Upload `.csv`, `.xlsx`, `.json`, or `.zip` archives (with magic-byte content sniffing, ZIP-bomb protection, path-traversal blocking, and formula-injection sanitization).
- **Automatic profiling & charts:** Immediately computes row/column counts, missing values, duplicates, numeric statistics (min, max, mean, median, std dev, IQR outliers, histograms), categorical frequencies, and Pearson correlation matrices—with chunked streaming for large CSVs.
- **ZIP relationship detection:** Extracts multi-file archives into an isolated staging schema, infers primary/foreign-key relationships across files, and lets users review, confirm, or reject joins before querying.

### Semantic Understanding
- **Database-backed source of truth:** Stores versioned business metrics, dimensions, synonyms, and joins in the application database (`inferred`, `needs_review`, `confirmed`), with YAML import/export.
- **Graph + vector retrieval:** Combines **ChromaDB** (`schema_items`, `column_values`, `verified_examples`) with **NetworkX** shortest-path join discovery over enforced keys and approved semantic joins.

### Query Validation & Execution Safety
- **Full-tree AST enforcement:** Walks every node (`find_all`) in SQLGlot to block `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `DROP`, `ALTER`, `CREATE`, `TRUNCATE`, `GRANT`, `COPY`, `COMMAND`, and transaction statements—including inside PostgreSQL writable CTEs.
- **Allow-list & catalog protection:** Enforces a SQL function allow-list, blocks dangerous functions (`pg_sleep`, `pg_read_file`, `dblink`, `load_extension`, etc.) and system catalogs (`pg_catalog`, `information_schema`, `sqlite_master`), and blocks cartesian joins.
- **Execution guardrails:** Runs PostgreSQL `EXPLAIN (FORMAT JSON)` cost estimation, enforces `SET LOCAL statement_timeout` (`10s` default), caps results at `1,000` rows, and runs post-execution sanity checks.

### Business Insights & Calibrated Confidence
- **Server-composed headlines & charts:** Composes headlines from actual returned rows and selects deterministic `kpi`, `line`, `bar`, or `table` visualizations.
- **Evidence-based confidence:** Combines 8 pipeline signals (candidate agreement, validation, semantic metric usage, retrieval scores, assumptions, repair usage, sanity flags, verified-example similarity) with optional Platt-scaled logistic regression calibration (`backend/scripts/train_confidence.py`).
- **Workspaces, quotas & evaluation:** Argon2 + short-lived JWT authentication, strict workspace isolation, SlowAPI rate limiting, daily question/LLM budget caps, pinned KPIs, and an offline `A–F` evaluation harness.

### Implementation Status

| Status | Scope |
| :--- | :--- |
| **Implemented** | FastAPI backend, React 18 UI, PostgreSQL & SQLite adapters, AST validator, read-only executor, CSV/XLSX/JSON/ZIP upload & analytics, Dataset Details page, ChromaDB + NetworkX retrieval, semantic layer, calibrated confidence, auth/workspaces, query history, pins, quotas, and offline `A–F` evaluation harness. |
| **Environment-Dependent** | Live NL-to-SQL requires configuring an **Anthropic** `LLM_API_KEY` or running a local **Ollama** server (tests use `FakeLLM`). BIRD/Spider evaluation loaders require user-supplied benchmark files under `eval/datasets/`. Production stack (`docker-compose.prod.yml` + `Caddyfile`) targets single-VM deployment. |
| **Planned** | Additional SQL dialects (MySQL, DuckDB, Snowflake, BigQuery), horizontal multi-instance job/vector scaling, and scheduled recurring insight alerts. |

---

## System Architecture

```mermaid
flowchart LR
    User([Business User]) --> UI[React 18 + Vite UI]
    UI -->|REST & SSE| API[FastAPI Gateway]

    subgraph Backend["TrustSQL Core (backend/app)"]
        API --> Auth[Auth, Rate Limits & Workspace Guard]
        API --> Ingest[Upload, Streaming Profiler & ZIP Staging]
        API --> Sem[Versioned Semantic Layer]
        API --> Pipe[Ask Pipeline]

        Pipe --> Ret[ChromaDB + NetworkX Retrieval]
        Pipe --> LLM[LLM Provider: Anthropic / Ollama]
        Pipe --> Val[SQLGlot AST Validator & Cost Guard]
        Val --> Exec[Read-Only Executor]
        Exec --> Score[Calibrated Confidence & Explainer]
    end

    Exec -->|Read-Only Role + Timeout| Target[(PostgreSQL / SQLite / Staged Datasets)]
    API --> AppDB[(App DB: PostgreSQL 16 / SQLite)]
```

**From question to verified insight:**
1. **Scope & Retrieve:** Verifies workspace ownership, checks for ambiguity, and retrieves relevant schema items, value matches, verified examples, and valid join paths.
2. **Generate & Validate:** Prompts the configured LLM with active dialect rules, parses structured SQL, and validates the full SQLGlot AST + PostgreSQL `EXPLAIN` cost.
3. **Execute & Explain:** Runs the query in a read-only transaction with timeout and row cap, checks for join explosions or unexpected nulls, scores confidence, and composes a factual summary.

---

## Screenshots & Visual Walkthrough

> *No UI screenshots are currently committed in `docs/screenshots/`. Add PNG/GIF captures to the paths below to populate this showcase. Committed offline evaluation charts are available in `eval/reports/`.*

| View | Suggested Asset Path | What It Shows |
| :--- | :--- | :--- |
| **Ask Workspace** | `docs/screenshots/ask-workspace.png` | Plain-English composer, SSE stage stepper, KPI/table/chart answer card, and calibrated confidence chip |
| **SQL & Lineage Drawer** | `docs/screenshots/sql-explanation-drawer.png` | Syntax-highlighted SQL, plain-English step breakdown, assumptions, and table/column lineage |
| **Dataset Upload & ZIP Mapping** | `docs/screenshots/dataset-upload-zip.png` | Drag-and-drop CSV/XLSX/ZIP ingestion, data quality profile, and detected multi-file join review |
| **Dataset Details & Analytics** | `docs/screenshots/dataset-details-analytics.png` | Column overview, numeric histograms, categorical bar charts, correlation heatmap, and searchable preview |
| **Overview & Semantic Layer** | `docs/screenshots/overview-semantic-layer.png` | Pinned workspace KPIs, recent queries, and versioned metric approval workflow |

<details>
<summary>View committed evaluation charts (<code>eval/reports/</code>)</summary>

- `eval/reports/b15_final_demo_shop_ablation.png` — Offline ablation comparison across configs `A–F` on the custom `demo_shop` suite
- `eval/reports/b15_final_demo_shop_reliability.png` — Confidence calibration reliability diagram

</details>

---

## Quick Start

### Prerequisites
- **Docker & Docker Compose** (recommended), or **Python 3.11+** and **Node.js 20+ / npm**
- **Anthropic API key** (`LLM_API_KEY`) or a local **Ollama** instance (`OLLAMA_URL`) for live SQL generation

### 1. Configure Environment

```bash
git clone https://github.com/MEKALA-VIGNESHWAR/TrustSQL.git
cd TrustSQL
cp .env.example .env
```

Update `.env` with your local secrets (`LLM_API_KEY` or `LLM_PROVIDER=ollama`, `JWT_SECRET`, and a Fernet `ENCRYPTION_KEY`).

### 2. Run with Docker Compose

Starts `postgres-app` (`5432`), `postgres-demo` (`5433`), FastAPI `backend` (`8000`), and Nginx `frontend` (`3000`):

```bash
docker compose up --build -d
```

Open:
- **App UI:** `http://localhost:3000`
- **API Health:** `http://localhost:8000/api/health`
- **OpenAPI Docs (non-production):** `http://localhost:8000/docs`

<details>
<summary><strong>Seed the <code>demo_shop</code> target database</strong></summary>

```bash
python -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
backend/.venv/Scripts/python.exe data/demo_shop/seed.py
```

*(On Linux/macOS, use `backend/.venv/bin/python`.)*

</details>

---

## Technical Documentation

### Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend & API** | Python 3.11, FastAPI `0.165`, Uvicorn, Pydantic v2, pydantic-settings |
| **Databases & Migrations** | SQLAlchemy `2.0`, psycopg `3`, Alembic, PostgreSQL `16`, SQLite |
| **SQL & Retrieval** | SQLGlot `30.38`, ChromaDB `1.5`, Sentence Transformers (`all-MiniLM-L6-v2`), NetworkX |
| **Data & ML** | Pandas `3.1`, OpenPyXL `3.1`, NumPy, scikit-learn |
| **LLM & Resilience** | Anthropic SDK `2.18`, Ollama HTTP client, Tenacity |
| **Security** | Argon2-cffi, PyJWT, Cryptography (Fernet), SlowAPI, Bandit, pip-audit |
| **Frontend** | React `18`, TypeScript `5.9`, Vite `5`, Tailwind CSS, shadcn/ui, TanStack Query & Table, Recharts, CodeMirror |
| **Testing & Ops** | Pytest, Ruff, Mypy, Vitest, Playwright, Docker Compose, Caddy, GitHub Actions |

### Repository Structure

```text
TrustSql/
├── backend/
│   ├── app/
│   │   ├── api/           # REST & SSE routers (ask, auth, workspaces, sources, schema, semantic, uploads, eval, feedback, health)
│   │   ├── core/          # Pipeline, SQLGlot validator, executor, profiler, analytics, ZIP handler, retrieval, confidence
│   │   ├── db/            # SQLAlchemy models, PostgreSQL/SQLite adapters, Alembic migrations
│   │   ├── llm/           # Provider interface (Anthropic, Ollama, FakeLLM) & versioned prompts
│   │   └── schemas/       # Pydantic v2 contracts
│   ├── scripts/           # Confidence calibration training script
│   ├── tests/             # Unit, integration, security, and adversarial test suites
│   └── openapi.json       # Exported OpenAPI spec
├── frontend/
│   ├── src/
│   │   ├── api/           # Typed API clients & openapi-typescript generated types
│   │   ├── components/    # Ask thread, SQL viewer, result table, charts, UI primitives
│   │   └── pages/         # Ask, Overview, Data Sources, Dataset Details, Data Explorer, Semantic Layer, Insights, History, Trust Center, Eval, Settings
│   └── e2e/               # Playwright end-to-end specs
├── data/
│   ├── demo_shop/         # Sample PostgreSQL schema, read-only role SQL, and seed script
│   └── semantic/          # Semantic layer YAML files
├── eval/                  # Offline A–F evaluation harness, adversarial corpus, datasets, reports
├── docs/                  # Operational runbook (RUNBOOK.md), reports, screenshots
├── scripts/               # Production backup/restore (backup_pg.sh, restore_pg.sh), smoke test, load test
├── docker-compose.yml     # Local multi-container stack
├── docker-compose.prod.yml# Production stack (Caddy TLS + one-shot migration job)
├── DEPLOYMENT.md          # Single-VM production deployment guide
└── Makefile               # Convenience targets (seed, migrate, test, eval)
```

<details>
<summary><strong>Manual Local Setup (Windows PowerShell &amp; Linux/macOS)</strong></summary>

#### Backend — Windows PowerShell
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

#### Backend — Linux / macOS
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

#### Frontend (Vite Dev Server at `http://localhost:5173`)
```bash
cd frontend
npm install
npm run dev
```

</details>

<details>
<summary><strong>Key Environment Variables (<code>.env.example</code>)</strong></summary>

| Variable | Purpose | Default in `.env.example` |
| :--- | :--- | :--- |
| `APP_ENV` | `development`, `test`, or `production` (production blocks `AUTH_ENABLED=false` and pending migrations) | `development` |
| `AUTH_ENABLED` | Enable Argon2 + JWT authentication | `true` |
| `APP_DB_URL` | Application metadata database DSN | PostgreSQL app DSN |
| `TARGET_DB_URL` | Target analytics database DSN (read-only role) | PostgreSQL `demo_shop` DSN |
| `LLM_PROVIDER` | `anthropic` or `ollama` | `anthropic` |
| `LLM_MODEL` / `LLM_MODEL_FAST` | Primary SQL generation model and fast explainer model | `claude-sonnet-5-5` / `claude-haiku-5-5` |
| `LLM_API_KEY` / `OLLAMA_URL` | Provider credentials or local Ollama endpoint | Placeholder / `http://localhost:11434` |
| `JWT_SECRET` / `ENCRYPTION_KEY` | JWT signing key and Fernet key for encrypting stored DSNs | Replace in `.env` |
| `QUERY_TIMEOUT_S` / `ROW_LIMIT` | Per-query statement timeout and max returned rows | `10` / `1000` |
| `CONFIDENCE_ABSTAIN` | Minimum calibrated confidence score required to answer | `0.35` |
| `MAX_UPLOAD_MB` / `MAX_ZIP_UNCOMPRESSED_MB` | Upload size and ZIP extraction safety caps | `25` / `100` |
| `DAILY_QUESTION_QUOTA` / `DAILY_LLM_BUDGET_USD` | Per-workspace daily usage and LLM spend limits | `500` / `5.0` |

</details>

<details>
<summary><strong>Testing, Linting &amp; Offline Evaluation Commands</strong></summary>

#### Backend Checks (from `backend/`)
```powershell
.\.venv\Scripts\ruff.exe check app tests ..\data\demo_shop\seed.py
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\pytest.exe -v
```

#### Frontend Checks (from `frontend/`)
```bash
npm run lint
npm test
npm run build
```

#### Offline Evaluation Harness (`eval/`)
```powershell
cd backend
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, '..'); from pathlib import Path; from eval.harness import load_demo_shop_dataset, run_configs_a_to_f; items = load_demo_shop_dataset(Path('../eval/datasets/custom/demo_shop_eval.json')); print(run_configs_a_to_f(items)['F'])"
```

*Note: Place user-supplied BIRD Dev and Spider Dev files in `eval/datasets/bird_dev/` and `eval/datasets/spider_dev/` respectively (never mixed with `demo_shop` in reports).*

</details>

---

## Contributing

1. Branch from `feature/trustsql-backend-completion` (or `main`).
2. Add tests for new behavior and failure paths (`backend/tests/` or `frontend/src/**/*.test.*`).
3. Verify `ruff`, `mypy`, `pytest`, `npm run lint`, `npm test`, and `npm run build` pass before opening a pull request.
4. Never commit `.env` files, API keys, or local database/vector artifacts.

> **License:** No `LICENSE` file is currently present in the repository root. Please check with the repository maintainer before external redistribution.
