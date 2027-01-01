"""Labelled precision/recall benchmark for heuristic semantic SQL verification."""

from __future__ import annotations

from app.core.semantic_verifier import verify_sql_semantics
from app.schemas.schema import ColumnProfile, TableProfile

_TABLES = [
    TableProfile(
        name="orders",
        row_count=1000,
        columns=[
            ColumnProfile(name="order_id", data_type="INTEGER", nullable=False, is_primary_key=True, null_pct=0.0, unique_pct=100.0),
            ColumnProfile(name="customer_id", data_type="INTEGER", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=20.0),
            ColumnProfile(name="amount", data_type="REAL", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=85.0),
            ColumnProfile(name="quantity", data_type="INTEGER", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=5.0),
            ColumnProfile(name="order_date", data_type="TEXT", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=30.0),
            ColumnProfile(name="status", data_type="TEXT", nullable=True, is_primary_key=False, null_pct=2.0, unique_pct=0.4),
        ],
    ),
    TableProfile(
        name="customers",
        row_count=200,
        columns=[
            ColumnProfile(name="customer_id", data_type="INTEGER", nullable=False, is_primary_key=True, null_pct=0.0, unique_pct=100.0),
            ColumnProfile(name="region", data_type="TEXT", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=2.0),
        ],
    ),
]

# Labelled cases: (case_id, question, sql, expected_valid)
_LABELLED_CASES: list[tuple[str, str, str, bool]] = [
    # --- True Positives (correct SQL -> should verify True) ---
    ("ok_revenue_sum", "What is total revenue?", "SELECT SUM(amount) AS total_revenue FROM orders", True),
    ("ok_order_count", "How many orders exist?", "SELECT COUNT(*) AS order_count FROM orders", True),
    ("ok_avg_amount", "What is the average order amount?", "SELECT AVG(amount) AS avg_amt FROM orders", True),
    (
        "ok_group_by_region",
        "Total revenue by region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.region",
        True,
    ),
    (
        "ok_date_filter",
        "What was revenue in 2024?",
        "SELECT SUM(amount) AS rev FROM orders WHERE SUBSTR(order_date, 1, 4) = '2024'",
        True,
    ),
    (
        "ok_null_is_null",
        "Count orders with missing status",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status IS NULL",
        True,
    ),
    (
        "ok_cte_agg",
        "Total revenue per region",
        "WITH o2 AS (SELECT customer_id, amount FROM orders) SELECT c.region, SUM(o2.amount) AS rev FROM o2 JOIN customers c ON o2.customer_id = c.customer_id GROUP BY c.region",
        True,
    ),
    # --- True Negatives (semantically broken SQL -> should verify False) ---
    (
        "bad_qty_for_revenue",
        "What was our total revenue?",
        "SELECT SUM(quantity) AS total_rev FROM orders",
        False,
    ),
    (
        "bad_avg_for_count",
        "How many orders were placed?",
        "SELECT AVG(amount) AS cnt FROM orders",
        False,
    ),
    (
        "bad_missing_group_by",
        "Show total revenue by region",
        "SELECT SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
        False,
    ),
    (
        "bad_missing_date_filter",
        "What was our total revenue in 2024?",
        "SELECT SUM(amount) AS rev FROM orders",
        False,
    ),
    (
        "bad_equals_null",
        "Find orders with NULL status",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status = NULL",
        False,
    ),
]


def test_semantic_verifier_labelled_precision_and_recall() -> None:
    """Measure TP/FP/TN/FN precision and recall on independently labelled semantic test cases."""
    tp = fp = tn = fn = 0
    mismatches: list[str] = []

    for case_id, question, sql, expected_valid in _LABELLED_CASES:
        res = verify_sql_semantics(
            question=question,
            sql=sql,
            dialect="sqlite",
            tables=_TABLES,
        )
        predicted_valid = res.verified
        if expected_valid and predicted_valid:
            tp += 1
        elif not expected_valid and predicted_valid:
            fp += 1
            mismatches.append(f"FP:{case_id} ({res.explanation})")
        elif not expected_valid and not predicted_valid:
            tn += 1
        else:
            fn += 1
            mismatches.append(f"FN:{case_id} ({res.explanation})")

    precision = tp / max(tp + fp, 1)
    recall = tp / max(tp + fn, 1)
    assert precision >= 0.85, f"Precision too low ({precision:.2f}): {mismatches}"
    assert recall >= 0.85, f"Recall too low ({recall:.2f}): {mismatches}"
    assert tn >= 4, f"Too few semantic defects caught (TN={tn}): {mismatches}"
