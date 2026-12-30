# Universal Data Ingestion & Dataset Management

TrustSQL allows business teams to upload standalone files (`.csv`, `.xlsx`, `.json`) or multi-table `.zip` bundles and immediately query them through the same validated, read-only SQL pipeline as live operational databases.

---

## 1. Supported Formats & Detection Pipeline

### 1.1 CSV Ingestion
- **Encoding Detection**: Probes UTF-8 (with BOM stripping), UTF-16, CP1252, and Latin-1 cleanly without silent replacement corruption.
- **Delimiter Auto-Detection**: Inspects header and sample lines via `csv.Sniffer` and frequency heuristics across `,`, `;`, `\t`, and `|`.
- **Ragged Row & Duplicate Column Handling**: Pads ragged rows with `NULL` while recording data-quality warnings, sanitizes SQL identifiers (`sanitize_identifier`), and deduplicates colliding column headers (`col`, `col_2`, ...).
- **Streaming Large Files**: Enforces `MAX_UPLOAD_ROWS` (`250,000` rows) during chunked reads to bound memory usage.

### 1.2 Excel (`.xlsx`) Ingestion
- **Workbook Inspection**: Verifies OOXML magic bytes, enumerates all worksheet names, and allows explicit sheet selection during profiling and import.
- **Safe Value Extraction**: Parses workbooks using `openpyxl` (`data_only=True`, `read_only=True`) so formulas and VBA macros are never executed.
- **Formula-Injection Sanitization**: Prefixes leading formula triggers (`=`, `+`, `-`, `@`) on untrusted string cells when exporting or staging.

### 1.3 Multi-Dataset ZIP Bundles (`POST /api/workspaces/{workspace_id}/datasets/upload-zip`)
- **Archive Security**: Rejects path traversal (`../`), absolute paths, symlinks, nested archives (`.zip`, `.tar`, `.gz`, `.7z`, `.rar`), member counts `> 25`, per-file limits, and total uncompressed bytes exceeding `MAX_ZIP_UNCOMPRESSED_MB` (default `100 MB`).
- **Transactional Multi-Table Staging**: Stages all valid CSV/XLSX/JSON members into an isolated per-dataset SQLite file (or isolated PostgreSQL `ds_<id>` schema). If any critical staging error or cumulative row-limit violation occurs, all partially written tables and files are rolled back and cleaned up automatically.

---

## 2. Automatic Profiling & Relationship Discovery

Upon import, TrustSQL profiles every staged table (`backend/app/core/profiler.py` & `dataset_analytics.py`):
- **Column Statistics**: Inferred data types, row counts, `null_pct`, `unique_pct`, primary-key candidates, numeric distributions (min, max, mean, median, std dev, IQR outliers, histograms), categorical top frequencies, and Pearson correlation matrices.
- **Relationship Discovery**:
  - Evaluates column name patterns (`cust_id` -> `customers.cust_id` or `customers.id`), compatible data type families, target column uniqueness (`unique_pct >= 98%`, `null_pct <= 5%`), and actual sampled value overlap (`>= 0.85`).
  - Every relationship carries an explicit origin label:
    - `enforced`: Backed by a database `FOREIGN KEY` constraint.
    - `user_confirmed`: Explicitly reviewed and confirmed by a workspace `ANALYST`/`ADMIN`/`OWNER`.
    - `inferred`: Suggested by heuristics—surfaced in Dataset Details for review, **never** silently treated as an enforced join by the Ask retrieval graph until confirmed.

---

## 3. Dataset Management Lifecycle

| Capability | Endpoint | Minimum Role |
| :--- | :--- | :--- |
| List datasets | `GET /api/workspaces/{ws_id}/datasets` | `VIEWER` |
| Upload CSV / XLSX / JSON | `POST /api/workspaces/{ws_id}/datasets/upload` | `ANALYST` |
| Upload multi-table ZIP | `POST /api/workspaces/{ws_id}/datasets/upload-zip` | `ANALYST` |
| Inspect analytics & quality | `GET /api/workspaces/{ws_id}/datasets/{ds_id}` | `VIEWER` |
| Paginated multi-table preview | `GET /api/workspaces/{ws_id}/datasets/{ds_id}/preview?table_name=...` | `VIEWER` |
| Confirm / reject relationships | `PUT /api/workspaces/{ws_id}/datasets/{ds_id}/relationships` | `ANALYST` |
| Rename staged table | `PATCH /api/workspaces/{ws_id}/datasets/{ds_id}/tables/{table_name}` | `ANALYST` |
| Re-upload & refresh dataset | `PUT /api/workspaces/{ws_id}/datasets/{ds_id}/reupload` | `ANALYST` |
| Delete dataset & drop staging | `DELETE /api/workspaces/{ws_id}/datasets/{ds_id}` | `ADMIN` |

Abandoned temporary uploads (`status IN ('uploaded', 'failed')`) older than `DATASET_RETENTION_HOURS` (default `24` hours) are purged by `cleanup_expired_staging_datasets()`.
