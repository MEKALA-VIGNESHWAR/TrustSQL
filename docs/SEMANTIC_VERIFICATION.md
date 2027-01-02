# Deterministic Semantic SQL Verification

Syntactically valid, read-only SQL can still produce a dangerously wrong business answer—for example, running `SELECT SUM(quantity) FROM orders` when a user asks *"What was our total revenue last month?"*.

TrustSQL solves this with a dedicated, deterministic **Semantic SQL Verifier** (`backend/app/core/semantic_verifier.py`) that inspects the SQLGlot AST against the user's question, profiled schema metadata, relationship cardinalities, and confirmed semantic-layer definitions **before** any answer is accepted.

---

## 1. Deterministic Verification Checks

| Check | Code | Severity | What It Prevents |
| :--- | :--- | :--- | :--- |
| **Metric Column Intent** | `METRIC_COLUMN_MISMATCH` / `NO_MONETARY_COLUMN` | `error` | Summing `quantity`, `count`, or ID columns for monetary questions (*revenue, sales, spend, profit*), or inventing revenue when the schema has no monetary column. |
| **Approved Semantic Metric** | `APPROVED_METRIC_DRIFT` | `warning` / `error` | Ignoring a `confirmed` semantic-layer metric formula or required business filter (e.g., `status = 'completed'`). |
| **Aggregation Function Alignment** | `AGGREGATION_MISMATCH` | `error` | Using `COUNT(...)` when the question asks for a total monetary sum or average, or omitting aggregation on summary KPI questions. |
| **Relative & Explicit Date Filters** | `MISSING_DATE_FILTER` | `error` | Answering time-bounded questions (*last month, in 2026, Q1, yesterday*) without filtering an available date/timestamp column in `WHERE` or `HAVING`. |
| **Grouping Dimension Completeness** | `MISSING_GROUP_BY` / `UNGROUPED_PROJECTION` | `error` | Asking for breakdowns (*"by region"*, *"per category"*) without a `GROUP BY` dimension, or projecting non-aggregated columns absent from `GROUP BY`. |
| **Join Predicate & Key Validity** | `UNAPPROVED_JOIN_PATH` | `warning` | Joining tables on columns unrelated to enforced/confirmed foreign keys when a known relationship exists. |
| **1-to-Many Fan-Out Duplicate Risk** | `JOIN_FANOUT_AGGREGATION_RISK` | `error` / `warning` | Summing a parent-table measure (e.g., `SUM(orders.total_amount)`) across a 1-to-many child join (`JOIN order_items`) without pre-aggregating at the parent grain. |
| **NULL & Division Safety** | `INVALID_NULL_COMPARISON` / `UNSAFE_DIVISION` | `error` / `warning` | Writing `= NULL` / `!= NULL` (which always evaluates to `UNKNOWN` in SQL) instead of `IS NULL` / `IS NOT NULL`, or dividing without `NULLIF(..., 0)`. |

---

## 2. Structured Verifier Output

`verify_sql_semantics()` returns a `SemanticVerificationResult` containing:

- `verified: bool` — `False` whenever any `error`-severity semantic mismatch is detected.
- `score: float` — Deterministic `[0.0, 1.0]` alignment score folded into the 8-feature calibrated confidence vector (never LLM self-reported confidence).
- `issues: list[SemanticIssue]` — Structured `{code, severity, message, evidence}` records.
- `explanation: str` — Plain-English summary surfaced to non-technical users when a query is repaired or abstained.
- `suggested_repair: str | None` — Actionable hint passed into the 1-step structured SQL repair prompt (`generator.py`).
- `needs_clarification: bool` — Signals when missing business definitions require user clarification.

---

## 3. Pipeline Integration

1. **Early-Exit Gate**: Candidate 1 (`temperature=0`) can early-exit **only** if both `validate_sql()` and `verify_sql_semantics()` pass.
2. **Multi-Candidate Ranking**: `rank_candidates()` disqualifies candidates with `verified=False` and ranks remaining candidates by semantic score, result agreement, and approved-metric compliance.
3. **1-Step Repair & Honest Abstention**: If all initial candidates fail semantic verification (and the schema actually contains the required data, e.g., a monetary column exists), TrustSQL runs **one** bounded repair attempt feeding `suggested_repair` back to the generator. If the repaired SQL still fails verification—or if the schema lacks the requested business concept altogether—TrustSQL returns `status="abstained"` with a clear explanation rather than returning a plausible-looking wrong number.
