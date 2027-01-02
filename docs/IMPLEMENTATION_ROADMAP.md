# TrustSQL — Architecture Audit & Universal BI Platform Implementation Roadmap

*Generated from live repository inspection on 2026-12-26.*

---

## 1. Current State & Architecture Overview

TrustSQL is currently a modular FastAPI + React 18 natural-language-to-SQL application with single-owner workspaces, PostgreSQL and SQLite read-only target adapters, CSV/XLSX/JSON/ZIP dataset upload & staging, ChromaDB + NetworkX schema retrieval, a versioned JSON semantic layer, SQLGlot AST validation, calibrated confidence scoring, and an offline `A–F` evaluation harness.

### 1.1 Backend Module Map (`backend/app/`)
- **Entry & Config**:
  - `main.py`: FastAPI app factory, request correlation ID middleware, security headers & max-body middleware, structured error handlers, lifespan migration check & embedding preloader, Prometheus `/api/metrics` stub.
  - `config.py`: `pydantic-settings` validated settings (`APP_DB_URL`, `JWT_SECRET`, `ENCRYPTION_KEY`, LLM & quota settings).
- **API Routers (`backend/app/api/`)**:
  - `health.py`: `GET /api/health`, `GET /api/ready`
  - `auth.py`: `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
  - `workspaces.py`: `GET/POST /api/workspaces`, `GET/PATCH/DELETE /api/workspaces/{workspace_id}`
  - `sources.py`: `GET /api/sources/catalog`, `GET/POST /api/workspaces/{workspace_id}/sources`, `POST .../test`, `DELETE .../{source_id}`
  - `schema.py`: `POST .../profile`, `GET .../schema`, `PATCH .../schema/privacy`
  - `semantic.py`: `GET/PUT .../semantic`, `POST .../bootstrap`, `POST .../test-metric`, `GET .../export-yaml`, `POST .../import-yaml`
  - `uploads.py`: `GET .../datasets`, `POST .../datasets/upload`, `POST .../datasets/upload-zip`, `GET .../datasets/{id}`, `GET .../preview`, `POST .../analytics/refresh`, `POST .../profile`, `POST .../import`, `PUT .../relationships`, `DELETE .../datasets/{id}`
  - `ask.py`: `POST /api/ask`, `POST /api/ask/clarify`, `GET /api/ask/{query_id}`, `GET /api/ask/{query_id}/events`, `POST /api/ask/{query_id}/cancel`
  - `feedback.py`: `POST /api/feedback`, `POST /api/feedback/{id}/verify`, `GET /api/workspaces/{id}/overview`, `GET .../history`, `GET/POST/DELETE .../pins`, `POST .../pins/{id}/refresh`, `GET/POST .../insights`, `GET .../usage`
  - `eval.py`: `GET/POST /api/workspaces/{id}/eval/runs`, `GET .../runs/{run_id}`
  - `deps.py`: Bearer JWT resolution (`get_current_user`), owner-only workspace check (`get_workspace_for_user`), SlowAPI limiter.
- **Core Services (`backend/app/core/`)**:
  - `validator.py`: SQLGlot AST inspection, function allow-list, cartesian join check, LIMIT clamp, PostgreSQL `EXPLAIN (FORMAT JSON)` cost check, post-execution sanity checks.
  - `executor.py`: `ValidatedQuery` token check, read-only execution, positional result hashing.
  - `pipeline.py`, `analyzer.py`, `generator.py`, `explainer.py`: End-to-end Ask pipeline, rule-based ambiguity analyzer, multi-candidate generator/ranker + 1-step repair, deterministic headline & chart hint composer.
  - `profiler.py`, `uploads.py`, `zip_bundle.py`, `dataset_analytics.py`: Schema profiler, CSV/XLSX/JSON parser & formula sanitizer, ZIP extractor & multi-table staging, streaming analytics & preview.
  - `retrieval.py`, `embeddings.py`: ChromaDB collections (`schema_items`, `column_values`, `verified_examples`) + NetworkX Steiner-tree join expansion.
  - `semantic.py`: Semantic bootstrap, synonym matching, YAML import/export, metric test helper.
  - `confidence.py`: 8-feature vector, hand-weighted fallback, Platt-scaled logistic regression loader, ECE/Brier/bootstrap CI helpers.
  - `security.py`, `crypto.py`, `logging.py`, `errors.py`, `cache.py`, `usage.py`, `insights.py`.
- **Database & LLM (`backend/app/db/`, `backend/app/llm/`)**:
  - `db/models.py`: 15 SQLAlchemy 2.0 ORM tables across migrations `0001`–`0010`.
  - `db/adapters/`: `DataAdapter` ABC (`base.py`), `PostgresAdapter` (`postgres.py`), `SqliteAdapter` (`sqlite.py`).
  - `llm/`: `LLMProvider` ABC, `AnthropicProvider`, `OllamaProvider`, `FakeLLMProvider`, versioned `prompts.py`.

### 1.2 Frontend Module Map (`frontend/src/`)
- **Shell & Routing**: `App.tsx`, `lib/routes.ts`, `components/Layout.tsx`, `AppHeader.tsx`, `AppSidebar.tsx`, `MobileTabBar.tsx`, `CommandPalette.tsx`, `DetailsDrawer.tsx`.
- **Pages (`frontend/src/pages/`)**: `OverviewPage.tsx`, `AskPage.tsx`, `DataSourcesPage.tsx`, `DatasetDetailsPage.tsx`, `DataExplorerPage.tsx`, `SemanticLayerPage.tsx`, `InsightsPage.tsx`, `QueryHistoryPage.tsx`, `TrustCenterPage.tsx`, `EvaluationPage.tsx`, `SettingsPage.tsx`.
- **Ask & Analytics Components**: `AnswerCard.tsx`, `AnswerDetailsContent.tsx`, `ChartPanel.tsx` (Recharts), `ResultTable.tsx` (TanStack Table + Virtual), `SqlViewer.tsx` (CodeMirror 6), `StageStepper.tsx`, `TrustChip.tsx`, `Sparkline.tsx`.
- **API Layer (`frontend/src/api/`)**: `runtime.ts`, `ask.ts`, `uploads.ts`, `schema.ts`, `semantic.ts`, `overview.ts`, `history.ts`, `insights.ts`, `eval.ts`, `mock.ts` (`VITE_USE_MOCKS` gated), `generated.ts` (OpenAPI types).

### 1.3 Current Entity-Relationship Overview (Migrations `0001`–`0010`)
- `users (1) ──< workspaces (1) ──< data_sources (1) ── (0..1) schema_metadata`
- `data_sources (1) ──< semantic_layer_versions`
- `workspaces (1) ──< uploaded_datasets (>── 0..1 data_sources)`
- `workspaces (1) ──< query_logs (1) ──< candidates, clarifications, feedback`
- `workspaces (1) ──< query_cache, verified_examples, pinned_queries, insights, audit_log, eval_runs`

---

## 2. Critical Security, Reliability & Product Gaps Identified

### 2.1 Critical Security & Reliability Risks (Phase 1)
1. **Unqualified / Cross-Schema Table Validation Bypass (`backend/app/core/validator.py`)**:
   - `_check_schema_allowlist` inspects only `table.name` and ignores `table.catalog` and `table.db` (schema). If table `orders` exists in approved schema `ds_tenant_a`, a query referencing `public.orders` or `ds_tenant_b.orders` passes AST allow-list validation.
   - Ambiguous unqualified column references across joined tables are not flagged when a column exists in multiple referenced tables.
   - `PostgresAdapter.execute_readonly` sets `SET LOCAL search_path = "{self._schema}", public` when `self._schema != "public"`, exposing `public` tables on unqualified lookups instead of restricting strictly to `"{self._schema}"`.
2. **Incomplete PostgreSQL Privilege Inspection (`backend/app/db/adapters/postgres.py`)**:
   - `_check_readonly_privileges` queries `information_schema.table_privileges WHERE grantee = current_user` and `has_schema_privilege(current_user, 'public', 'CREATE')`. This misses **inherited role privileges**, **`PUBLIC` grants**, **`CREATE` privileges on non-`public` schemas** (e.g., staging schemas), and role attributes (`rolcreatedb`, `rolcreaterole`, `rolbypassrls`).
3. **Missing SQLite Execution Timeout (`backend/app/db/adapters/sqlite.py`)**:
   - `SqliteAdapter.execute_readonly` executes `del timeout_s`. `connect_args={"timeout": ...}` only configures SQLite's file-lock busy timeout, not query execution cancellation. Expensive cross-joins or expressions cannot be interrupted without `sqlite3.Connection.set_progress_handler` + a monotonic deadline.
4. **Read-Only Adapter & Upload Hardening (`postgres.py`, `sqlite.py`, `uploads.py`, `zip_bundle.py`, `api/uploads.py`)**:
   - `SqliteAdapter` does not reject `ATTACH DATABASE` or `PRAGMA` at connection level beyond `query_only`, and does not normalize timeout exceptions into a consistent `AppError(code="QUERY_TIMEOUT")`.
   - `upload_zip_dataset` calls `file.file.read()` without bounded streaming read (`max_bytes + 1`), risking memory exhaustion before `extract_zip_bundle_securely` checks `len(raw_bytes)`.
   - Staged upload imports across multiple tables/sheets are not wrapped in atomic rollback cleanup on partial failure, and row limits (`MAX_UPLOAD_ROWS`) need consistent enforcement across CSV, XLSX, JSON, and ZIP members.

### 2.2 AI Reliability & Retrieval Gaps (Phase 2)
1. **Disconnected Retrieval Signals (`pipeline.py`, `retrieval.py`)**:
   - `pipeline.py` hardcodes `retrieval_top_score = 0.7` (or `0.85` if any seed table exists) and `verified_example_similarity = 0.85 if has_verified_examples else 0.0` instead of computing real vector similarity scores from ChromaDB distances.
   - `semantic_context` passes only matched metric IDs (`json.dumps(matched_sem)`) instead of full metric SQL expressions, filters, descriptions, and join paths.
2. **Missing Semantic SQL Verifier**:
   - No post-generation semantic verifier checks whether the generated SQL actually computes the requested business metric, aggregation, date filter, grouping dimension, or join grain (e.g., `SELECT SUM(quantity) FROM orders` for `"total revenue last month"` currently passes AST validation and executes).

### 2.3 Platform & Enterprise Feature Gaps (Phases 3–9)
- **Universal Data Ingestion (Phase 3)**: CSV delimiter auto-detection (`;`, `\t`, `|`, `,`), dataset table rename, dataset re-upload/refresh, and explicit `enforced | user_confirmed | inferred` relationship origin tracking (`review_zip_relationships` currently overwrites confirmed joins as `origin="inferred"`).
- **Multi-User Workspaces, RBAC & Audit (Phase 4)**: Workspaces are single-owner (`workspace.owner_id == user.id` duplicated across routers). Missing `workspace_members` table, `OWNER | ADMIN | ANALYST | VIEWER` permission service, member management API/UI, and comprehensive audit logging across auth, sources, uploads, queries, dashboards, and reports.
- **Saved Queries & BI Dashboards (Phase 5)**: Missing `saved_queries`, `dashboards`, and `dashboard_widgets` models, CRUD + live widget execution APIs, and frontend Dashboard list/editor/canvas with KPI, Line, Bar, Pie, Area, and Table widgets.
- **Background Jobs, Scheduled Reports & Alerts (Phase 6)**: Missing durable job runner, `scheduled_reports`, `report_executions`, cron/interval schedule evaluation, email/webhook delivery, and frontend Reports page.
- **Additional Connectors & Observability (Phases 7–9)**: Add DuckDB (and MySQL adapter support), stage-by-stage Ask latency telemetry, Prometheus histograms/counters, OpenTelemetry tracing hooks, and complete documentation (`ARCHITECTURE.md`, `SECURITY.md`, `DATA_INGESTION.md`, `SEMANTIC_VERIFICATION.md`, `EVALUATION.md`, `DEPLOYMENT.md`).

---

## 3. Target Architecture & Milestone Roadmap

### Milestone 1: Critical Security & Reliability Fixes
- **Files to Modify / Create**:
  - `backend/app/core/validator.py`: Schema-qualified physical table validation (`catalog`, `db`/schema, `name`), approved schema context resolution, CTE shadowing rules, ambiguous unqualified column detection, system catalog blocking across all dialects.
  - `backend/app/core/semantic.py`, `backend/app/core/pipeline.py`, `backend/app/core/generator.py`, `backend/app/api/feedback.py`: Pass `allowed_schemas` / active target schema into `validate_sql`.
  - `backend/app/db/adapters/postgres.py`: Effective privilege inspection via `pg_roles`, `has_schema_privilege` across user schemas, `has_table_privilege` (covering inherited roles and `PUBLIC` grants), strict single-schema `search_path` for staged datasets, consistent `QUERY_TIMEOUT` error mapping.
  - `backend/app/db/adapters/sqlite.py`: Real execution-time cancellation via `set_progress_handler` + `time.monotonic()` deadline, guaranteed handler cleanup in `finally`, `QUERY_TIMEOUT` mapping, pooled connection reuse safety.
  - `backend/app/core/uploads.py`, `backend/app/core/zip_bundle.py`, `backend/app/api/uploads.py`: Bounded streaming read on ZIP upload, row-limit enforcement, nested-archive rejection, transactional multi-table staging with cleanup on partial failure, path-traversal regression guards.
  - `backend/tests/test_validator.py`, `backend/tests/test_adapters.py`, `backend/tests/test_uploads.py`, `backend/tests/test_zip_uploads.py`: Comprehensive adversarial and regression suites.

### Milestone 2: Trustworthy AI Analytics Engine
- **Files to Modify / Create**:
  - `backend/app/core/retrieval.py`: Return real similarity scores `[0, 1]` for top schema hits and verified examples; include join paths and column/table descriptions in formatted context; index historical verified queries.
  - `backend/app/core/semantic_verifier.py` *(new)*: Deterministic + rule-based semantic SQL verifier checking metric formula alignment, aggregation presence, date-filter requirements, `GROUP BY` dimension alignment, fan-out join cardinality/duplicate aggregation risk, and structured repair/clarification hints.
  - `backend/app/core/pipeline.py`, `backend/app/core/generator.py`, `backend/app/core/confidence.py`: Wire real retrieval similarity and semantic verification features into candidate ranking, clarification/abstention, and `ConfidenceFeatures`.
  - `eval/datasets/custom/demo_shop_eval.json`, `eval/harness.py`, `eval/metrics.py`: Expand labelled benchmark (`>= 120` questions across aggregation, filters, dates, joins, ambiguous, unanswerable, adversarial) and measure semantic correctness, execution accuracy, abstention precision/recall, ECE, and Brier score.
  - `backend/tests/test_semantic_verifier.py` *(new)*, `backend/tests/test_ask_pipeline.py`, `backend/tests/test_eval_harness.py`.

### Milestone 3: Universal Data Ingestion & Dataset Management
- **Files to Modify / Create**:
  - `backend/app/core/uploads.py`, `backend/app/core/zip_bundle.py`: Delimiter auto-detection (`csv.Sniffer` fallback), encoding detection, data-quality warnings, nested-archive rejection, transactional multi-table import.
  - `backend/app/api/uploads.py`, `backend/app/schemas/uploads.py`, `backend/app/schemas/schema.py`: Table rename endpoint, dataset re-upload/update endpoint, multi-table inspection for ZIP datasets, and `enforced | user_confirmed | inferred` relationship origin preservation.
  - `frontend/src/pages/DatasetDetailsPage.tsx`, `frontend/src/pages/DataSourcesPage.tsx`, `frontend/src/api/uploads.ts`: Table switcher, relationship confirmation UI, table rename, and re-upload actions.
  - `backend/tests/test_uploads.py`, `backend/tests/test_zip_uploads.py`.

### Milestone 4: Workspaces, RBAC & Audit Logging
- **Migrations**: `0011_workspace_rbac_and_audit.py` (`workspace_members` with unique `(workspace_id, user_id)` and `role` in `OWNER | ADMIN | ANALYST | VIEWER`; backfill existing owners; enrich `audit_log`).
- **Files to Modify / Create**:
  - `backend/app/core/permissions.py` *(new)*, `backend/app/core/audit.py` *(new)*: Centralized RBAC permission matrix and secret-safe audit logger.
  - `backend/app/api/deps.py`, `backend/app/api/workspaces.py`, `backend/app/api/members.py` *(new)*, and all workspace routers (`ask.py`, `uploads.py`, `sources.py`, `schema.py`, `semantic.py`, `feedback.py`, `eval.py`): Replace owner-only checks with role-checked membership dependencies and record audit events.
  - `frontend/src/pages/WorkspaceMembersPage.tsx` *(new)*, navigation & API client updates.
  - `backend/tests/test_rbac_and_audit.py` *(new)*.

### Milestone 5: Saved Queries & Business Intelligence Dashboards
- **Migrations**: `0012_saved_queries_and_dashboards.py` (`saved_queries`, `dashboards`, `dashboard_widgets`).
- **Files to Modify / Create**:
  - `backend/app/schemas/dashboards.py` *(new)*, `backend/app/api/dashboards.py` *(new)*: Saved query CRUD + re-validated execution; Dashboard & Widget CRUD (KPI, Line, Bar, Pie, Area, Table), layout reordering, date-filter execution.
  - `frontend/src/pages/DashboardsPage.tsx` *(new)*, `frontend/src/pages/DashboardDetailPage.tsx` *(new)*, `frontend/src/api/dashboards.ts` *(new)*, `ChartPanel.tsx` (Pie & Area support), "Save to Dashboard" flow from `AnswerCard.tsx`.
  - `backend/tests/test_dashboards.py` *(new)*, frontend dashboard component tests.

### Milestone 6: Background Jobs, Scheduled Reports & Alerts
- **Migrations**: `0013_jobs_and_scheduled_reports.py` (`background_jobs`, `scheduled_reports`, `report_executions`).
- **Files to Modify / Create**:
  - `backend/app/core/jobs.py` *(new)*, `backend/app/core/reports.py` *(new)*: Durable DB-backed job queue & worker pool (with optional Redis/RQ adapter hook, retries, cancellation, idempotency), schedule runner (daily/weekly/monthly, timezone-aware), SMTP email + webhook delivery adapters.
  - `backend/app/api/reports.py` *(new)*, `frontend/src/pages/ReportsPage.tsx` *(new)*, `frontend/src/api/reports.ts` *(new)*.
  - `backend/tests/test_reports_and_jobs.py` *(new)*.

### Milestone 7: Database Connectors & Production Observability
- **Files to Modify / Create**:
  - `backend/app/db/adapters/duckdb_adapter.py` *(new)* (and MySQL read-only adapter), `backend/app/core/validator.py` dialect mapping.
  - `backend/app/core/observability.py` *(new)*: Stage-by-stage Ask timings (`retrieval`, `generation`, `validation`, `execution`, `semantic_verification`, `formatting`), Prometheus metrics registry (counters & histograms), OpenTelemetry span hooks.
  - `backend/tests/test_connectors_and_observability.py` *(new)*.

### Milestone 8: End-to-End Verification, Documentation & Release
- **Files to Modify / Create**:
  - `backend/tests/test_e2e_platform_workflow.py` *(new)* & `frontend/e2e/app.spec.ts`: Full 12-step E2E workflow (register -> workspace -> ZIP upload -> inspect -> confirm relationships -> Ask -> validate -> view -> save to dashboard -> reopen -> schedule report -> second-user RBAC check).
  - `docs/ARCHITECTURE.md`, `docs/SECURITY.md`, `docs/DATA_INGESTION.md`, `docs/SEMANTIC_VERIFICATION.md`, `docs/EVALUATION.md`, `docs/DEPLOYMENT.md`, and verified `README.md`.

---

## 4. Completion Criteria & Final Status (All Milestones 0–8 Completed)
- [x] **Milestone 0**: Repository audit and architecture roadmap (`docs/IMPLEMENTATION_ROADMAP.md`).
- [x] **Milestone 1**: Schema-qualified `(catalog, schema, table)` SQL validation, effective PostgreSQL role/inherited/PUBLIC privilege verification, monotonic SQLite `set_progress_handler` query timeout, upload row/archive/transactional hardening, and security regression tests.
- [x] **Milestone 2**: Real ChromaDB cosine & lexical retrieval scores wired into Ask, deterministic AST `semantic_verifier.py`, 1-step semantic repair & abstention, and 180-question zero-leakage `demo_shop` benchmark verified against real seeded SQLite.
- [x] **Milestone 3**: CSV encoding/delimiter detection, multi-table XLSX/ZIP preview, inline table rename, dataset re-upload, and relationship discovery (`enforced`, `user_confirmed`, `inferred`).
- [x] **Milestone 4**: `WorkspaceMember` model + Alembic `0011`, centralized `OWNER | ADMIN | ANALYST | VIEWER` RBAC across all routers, JWT `jti` revocation, secret-redacted `AuditLog`, and `WorkspaceMembersPage` UI.
- [x] **Milestone 5**: `SavedQuery`, `Dashboard`, and `DashboardWidget` models + Alembic `0012`, live AST date-filtered execution APIs, and 6-widget Recharts `DashboardsPage` + `Save to Dashboard` flow.
- [x] **Milestone 6**: `BackgroundJob`, `ScheduledReport`, and `ReportExecution` models + Alembic `0013`, durable `JobManager` with idempotency/retries/cancellation, timezone scheduling, threshold alerts, SMTP/outbox delivery, and `ScheduledReportsPage` UI.
- [x] **Milestone 7**: `DuckDBAdapter` and `MySQLAdapter` connectors, 6-stage OpenTelemetry + Prometheus Ask pipeline telemetry on `/api/metrics`, and abandoned-upload retention cleanup.
- [x] **Milestone 8**: Complete 12-step E2E platform workflow test (`test_e2e_platform_workflow.py`), frontend `EnterprisePages.test.tsx`, OpenAPI regeneration, full `docs/*.md` suite, and verified `README.md`.
