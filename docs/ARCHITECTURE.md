# TrustSQL Architecture

TrustSQL is a modular-monolith **Universal Business Intelligence Platform** built with **FastAPI** (Python 3.11+, SQLAlchemy 2.0, SQLGlot, ChromaDB, NetworkX) and **React 18** (TypeScript, Vite, Tailwind CSS, TanStack Query/Table, Recharts, CodeMirror 6).

---

## 1. High-Level System Architecture

```mermaid
flowchart LR
    User([Workspace User]) --> UI[React 18 + Vite Frontend]
    UI -->|REST & SSE| API[FastAPI Application]

    subgraph Core["TrustSQL Modular Monolith (backend/app)"]
        API --> Auth[JWT Auth + JTI Revocation + RBAC Guard]
        API --> Ingest[CSV / XLSX / JSON / ZIP Ingestion & Profiler]
        API --> Sem[Versioned Semantic Layer]
        API --> Ask[Ask Pipeline Orchestrator]
        API --> Dash[Saved Queries & BI Dashboards]
        API --> Jobs[Durable JobManager & Scheduled Reports]
        API --> Obs[OpenTelemetry Spans + Prometheus Registry]

        Ask --> Ret[ChromaDB Vector + NetworkX Join Retrieval]
        Ask --> LLM[LLM Provider: Anthropic / Ollama / FakeLLM]
        Ask --> Val[SQLGlot Schema-Qualified AST Validator]
        Ask --> SVer[Deterministic Semantic SQL Verifier]
        SVer --> Exec[Read-Only Executor & Sanity Guards]
        Exec --> Conf[Calibrated Confidence & Abstention]
    end

    Exec -->|Read-Only Transactions + Timeouts| Targets[(PostgreSQL / SQLite / DuckDB / MySQL)]
    Jobs -->|SMTP or Outbox| Delivery([Email & Alert Delivery])
    API --> AppDB[(Application DB: PostgreSQL 16 / SQLite)]
```

---

## 2. Backend Module Map (`backend/app/`)

| Layer | Modules | Responsibilities |
| :--- | :--- | :--- |
| **Application & Entry** | `main.py`, `config.py` | FastAPI lifespan, pending-migration guard, request correlation IDs, security headers, size limits, structured error handlers, `/api/metrics`, validated `Settings`. |
| **Authentication & RBAC** | `core/security.py`, `core/permissions.py`, `core/audit.py`, `api/auth.py`, `api/workspaces.py` | Argon2id password hashing, short-lived JWTs with `jti` revocation on logout, `OWNER / ADMIN / ANALYST / VIEWER` workspace membership enforcement, secret-redacted `AuditLog`. |
| **Target DB Connectors** | `db/adapters/{base,postgres,sqlite,duckdb_adapter,mysql}.py`, `api/sources.py` | Unified `DataAdapter` interface supporting connection/privilege verification, schema & FK discovery, read-only execution, query cancellation timeouts, and row caps across **PostgreSQL**, **SQLite**, **DuckDB**, and **MySQL**. |
| **Ingestion & Dataset Mgmt** | `core/uploads.py`, `core/zip_bundle.py`, `core/profiler.py`, `core/dataset_analytics.py`, `api/uploads.py` | Magic-byte validation, CSV encoding & delimiter detection, XLSX sheet inspection, multi-file ZIP staging with rollback cleanup, relationship discovery (`enforced`, `user_confirmed`, `inferred`), table rename, dataset re-upload, and retention cleanup. |
| **AI Analytics Engine** | `core/{analyzer,retrieval,generator,validator,semantic_verifier,executor,confidence,explainer,pipeline}.py`, `api/ask.py` | Rule-first ambiguity/safety check, ChromaDB cosine + NetworkX Steiner-tree join retrieval, multi-candidate generation & 1-step repair, schema-qualified AST validation, deterministic semantic SQL verification, calibrated confidence scoring, and abstention. |
| **Dashboards & Engagement** | `api/dashboards.py`, `api/feedback.py`, `core/insights.py`, `core/usage.py` | Reusable `SavedQuery` definitions, `Dashboard` & `DashboardWidget` CRUD (`kpi`, `line`, `bar`, `pie`, `area`, `table`), AST-level live date filtering, query history, verified feedback, pins, and daily quotas. |
| **Workers & Scheduled Reports** | `core/jobs.py`, `core/delivery.py`, `api/reports.py` | Durable `background_jobs` worker pool with idempotency keys, exponential retries, and cancellation; timezone-aware daily/weekly/monthly `ScheduledReport` execution, metric threshold alerts, and SMTP/outbox delivery. |
| **Observability** | `core/observability.py`, `api/health.py` | OpenTelemetry spans and Prometheus histograms/counters across HTTP endpoints, all 6 Ask pipeline stages, SQLAlchemy connection pools, and background worker queues. |

---

## 3. Application Data Model (Alembic Migrations `0001`–`0013`)

Every tenant resource carries an indexed `workspace_id` foreign key (`ON DELETE CASCADE`) enforced at query time:

- **Identity & Governance**: `users`, `workspaces`, `workspace_members` (`UNIQUE(workspace_id, user_id)`), `audit_log`
- **Connections & Metadata**: `data_sources` (Fernet-encrypted DSNs), `uploaded_datasets`, `schema_metadata`, `semantic_layer_versions`
- **Ask & Trust Pipeline**: `query_logs`, `query_candidates`, `clarifications`, `query_cache`, `feedback`, `verified_examples`
- **BI & Automation**: `saved_queries`, `dashboards`, `dashboard_widgets`, `pinned_queries`, `insights`, `background_jobs`, `scheduled_reports`, `report_executions`, `eval_runs`, `eval_results`

---

## 4. Frontend Module Map (`frontend/src/`)

- **Shell & Navigation**: `App.tsx`, `lib/routes.ts`, `components/Layout.tsx`, `CommandPalette.tsx` (`Ctrl+K`)
- **Primary Views (`frontend/src/pages/`)**:
  1. `OverviewPage.tsx` (`/`) — Executive KPIs, pinned cards, usage quota summary, and recent activity.
  2. `AskPage.tsx` (`/ask`) — Natural-language composer, SSE stage stepper, `AnswerCard` (`Semantically Verified` badge, calibrated confidence chip, SQL/lineage drawer, and `Save to Dashboard` modal).
  3. `DashboardsPage.tsx` (`/dashboards`, `/dashboards/:dashboardId`) — Dashboard listing, widget canvas (`kpi`, `bar`, `line`, `area`, `pie`, `table`), AST date range filter bar, widget editor/reordering, and JSON export.
  4. `ScheduledReportsPage.tsx` (`/reports`) — Recurring schedules, timezone picker, threshold alert rules, immediate run trigger, execution history, and failed-run retry.
  5. `InsightsPage.tsx` (`/insights`) — Deterministic period-over-period and concentration findings backed by evidence SQL.
  6. `QueryHistoryPage.tsx` (`/history`) — Filterable audit log of workspace questions, feedback, and verified-example promotion.
  7. `DataSourcesPage.tsx` (`/sources`) & `DatasetDetailsPage.tsx` (`/datasets/:datasetId`) — Server source registration, CSV/XLSX/JSON/ZIP upload, ingestion diagnostics, multi-table preview, inline table rename, re-upload, and interactive relationship confirmation.
  8. `DataExplorerPage.tsx` (`/explorer`) & `SemanticLayerPage.tsx` (`/definitions`) — Schema browser and versioned business metric/dimension/synonym governance.
  9. `TrustCenterPage.tsx` (`/trust`), `WorkspaceMembersPage.tsx` (`/members`), `EvaluationPage.tsx` (`/lab`), and `SettingsPage.tsx` (`/settings`).

---

## 5. Architectural Boundaries & Honest Limitations

- **Single-Instance Default Deployment**: `JobManager` uses a bounded in-process thread pool persisted to the SQL `background_jobs` table, and ChromaDB uses a local persistent directory (`CHROMA_PERSIST_DIR`). Multi-replica horizontal scaling requires pointing `APP_DB_URL` to shared PostgreSQL and externalizing ChromaDB / distributed worker locks.
- **Server-Catalog Data Sources**: External database hosts are declared in `SERVER_SOURCES_JSON` (or `TARGET_DB_URL`) by operators rather than arbitrary user-supplied hostnames, preventing SSRF against internal network services.
