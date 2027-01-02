# TrustSQL Security Architecture

TrustSQL treats every LLM output, user prompt, database cell value, uploaded file, and client-supplied workspace identifier as **untrusted input**. No model-generated confidence score can ever override a validation, authorization, or database privilege check.

---

## 1. Defense-in-Depth SQL Execution Model

Every SQL statement executed across **Ask**, **Saved Queries**, **BI Dashboards**, **Pinned KPIs**, **Semantic Metric Tests**, **Verified Feedback**, and **Scheduled Reports** passes through four independent security layers:

### Layer 1: Schema-Qualified SQLGlot AST Validation (`backend/app/core/validator.py`)
1. **Single-Statement Parse**: Rejects empty queries, syntax errors, and multi-statement payloads (`; DROP TABLE ...`).
2. **Full-Tree Forbidden Node Walk (`tree.find_all`)**: Rejects `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `DROP`, `ALTER`, `CREATE`, `TRUNCATE`, `GRANT`, `COPY`, `COMMAND`, `SET`, `PRAGMA`, `USE`, `LOCK`, and transaction control nodes anywhere in the syntax tree—including inside writable PostgreSQL CTEs (`WITH del AS (DELETE ...) SELECT * FROM del`).
3. **System Catalog & File-Reader Blocking**: Blocks `pg_catalog`, `information_schema`, `pg_toast`, `pg_roles`, `pg_shadow`, `pg_authid`, `pg_stat_activity`, `sqlite_master`, `sqlite_schema`, `mysql`, `performance_schema`, `sys`, and `duckdb_*` metadata functions, as well as external file readers (`read_csv_auto`, `read_parquet`, `load_file`, `pg_read_file`, `lo_import`, `dblink`).
4. **Strict Function Allow-List**: Only allow-listed analytical SQL functions (`SUM`, `COUNT`, `AVG`, `DATE_TRUNC`, `COALESCE`, window functions, etc.) are permitted. Sleep/DoS functions (`pg_sleep`, `sleep`, `benchmark`, `randomblob`, `zeroblob`) are explicitly blocked.
5. **Canonical `(catalog, schema, table)` Verification**:
   - Physical table references are canonicalized to `(schema, table)` and verified against the workspace source's approved schema context.
   - References to unapproved schemas (e.g., `other_tenant.orders` or `public.orders` from an isolated `ds_<id>` dataset) are rejected even if the bare table name matches.
   - CTE names cannot shadow schema-qualified physical table checks.
   - Duplicate table aliases within a SELECT scope and ambiguous unqualified column references across joined tables are rejected.
6. **Join, Nesting & Recursion Guards**: Blocks `CROSS JOIN` / cartesian joins without `ON`/`USING`, caps subquery/CTE nesting depth, and blocks `WITH RECURSIVE` unless explicitly enabled.
7. **Automatic Row Cap & PostgreSQL Cost Guard**: Appends/clamps `LIMIT` (`ROW_LIMIT`, default `1,000`) and runs `EXPLAIN (FORMAT JSON)` on PostgreSQL to block queries exceeding `COST_THRESHOLD`.
8. **Opaque `ValidatedQuery` Token**: `execute_validated_query` refuses to execute any SQL not wrapped in a validator-minted `ValidatedQuery` instance.

### Layer 2: Database Privilege Verification on Source Registration
Before a data source can be registered, `adapter.test()` verifies effective non-writability without mutating data:
- **PostgreSQL (`PostgresAdapter`)**: Evaluates `pg_has_role(current_user, r.oid, 'USAGE')` across direct and inherited roles to reject `rolsuper`, `rolbypassrls`, `rolcreatedb`, and `rolcreaterole`; checks `has_schema_privilege(..., 'CREATE')` across non-system schemas; and checks `has_table_privilege` (covering `PUBLIC` grants) for `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, and `TRIGGER`.
- **SQLite (`SqliteAdapter`)**: Disables extension loading (`enable_load_extension(False)`), sets `PRAGMA trusted_schema = OFF`, and enforces/verifies `PRAGMA query_only = ON`.
- **DuckDB (`DuckDBAdapter`)**: Connects strictly with `read_only=True` (`access_mode = 'READ_ONLY'`), disables external host file access (`SET enable_external_access = false`), and rejects in-memory writable targets.
- **MySQL (`MySQLAdapter`)**: Inspects `SHOW GRANTS FOR CURRENT_USER()` and rejects roles holding `ALL PRIVILEGES`, `SUPER`, `FILE`, `GRANT OPTION`, or any DML/DDL privilege.

### Layer 3: Timed, Isolated Read-Only Execution
- **PostgreSQL**: Runs inside a read-only transaction with strict single-schema `SET LOCAL search_path = "<approved_schema>"` (no fallback to `public` for staged datasets) and `SET LOCAL statement_timeout`.
- **SQLite**: Enforces monotonic wall-clock cancellation via `sqlite3.Connection.set_progress_handler` (`250` VM instructions per check), resetting the handler and rolling back in `finally`.
- **DuckDB**: Enforces monotonic wall-clock cancellation via a daemon `threading.Timer` invoking `conn.interrupt()`.
- **MySQL**: Enforces `SET SESSION TRANSACTION READ ONLY`, `SET SESSION MAX_EXECUTION_TIME`, and wall-clock deadline checks.
- All adapters normalize execution timeouts to `AppError(code="QUERY_TIMEOUT", status_code=408)` and cap fetched rows at `max_rows + 1` to set `truncated=True` safely.

---

## 2. Prompt-Injection Hygiene & Data Privacy

- All user questions, schema identifiers, semantic definitions, and sample values sent to an LLM are wrapped in `<untrusted_data>` tags with closing-tag escaping (`prompts.py`).
- Raw query result rows are **never** logged; explanations send at most 3 sample rows, and workspace owners/admins can disable sending sample cell values altogether (`SEND_SAMPLE_VALUES=false` globally or per-source via `PATCH .../schema/privacy`).

---

## 3. Authentication, RBAC & Multi-Tenant Isolation

- **Authentication**: Passwords hashed with **Argon2id** (`argon2-cffi`). Short-lived HS256 JWTs carry unique `jti` claims supporting immediate server-side revocation via `POST /api/auth/logout`. Production startups (`APP_ENV=production`) fail fast if `AUTH_ENABLED=false` or secrets are missing/placeholder values.
- **Role-Based Access Control (`backend/app/core/permissions.py`)**:
  - `OWNER`: Full workspace lifecycle, member/role governance, sources, uploads, semantic definitions, queries, dashboards, and schedules.
  - `ADMIN`: Manage non-owner members, data sources, dataset uploads, dashboards, schedules, and audit logs.
  - `ANALYST`: Query approved sources, manage saved queries, create/edit dashboards, and schedule/run reports.
  - `VIEWER`: Read-only access to shared dashboards, scheduled report history, schema explorer, and query history.
- **Secret Protection**: Data source DSNs are encrypted at rest with **Fernet** (`ENCRYPTION_KEY`) and are never returned by API responses, error payloads, audit logs, or scheduled report deliveries. Structured JSON logs and `AuditLog` entries recursively redact keys matching `password`, `secret`, `token`, `dsn`, `api_key`, and `authorization`.

---

## 4. Upload & Archive Hardening

- Bounded streaming reads enforce `MAX_UPLOAD_MB` (default `25 MB`) before full buffering.
- Magic-byte signature sniffing rejects executables or disguised payloads regardless of file extension.
- ZIP extraction (`zip_bundle.py`) blocks path traversal (`../`, absolute paths, drive letters), symlinks, nested archives (`NESTED_ARCHIVE_NOT_ALLOWED`), excessive file counts, high compression ratios (ZIP bombs), and cumulative uncompressed byte/row limits (`MAX_UPLOAD_ROWS = 250,000`).
- Spreadsheet cells beginning with `=`, `+`, `-`, `@`, `\t`, or `\r` are neutralized against CSV/Excel formula injection, and `.xlsx` files are read with `data_only=True` without macro execution.
