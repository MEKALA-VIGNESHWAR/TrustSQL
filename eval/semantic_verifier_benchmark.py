"""Reproducible 54-case benchmark runner for TrustSQL's heuristic semantic SQL verifier.

Generates a versioned, auditable JSON artifact (default: reports/semantic_verifier/latest.json)
containing confusion matrix counts, accuracy/precision/recall/F1/FPR/FNR, per-category metrics,
explicit mismatch diagnostics, git commit SHA, UTC timestamp, and runtime duration.
Exits with non-zero status code when required benchmark quality thresholds are violated.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.semantic_verifier import verify_sql_semantics
from app.schemas.schema import ColumnProfile, RelationshipProfile, TableProfile
from app.schemas.semantic import SemanticLayerPayload, SemanticMetricDef

BENCHMARK_NAME = "semantic_sql_verifier"
BENCHMARK_VERSION = "1.0"

DEFAULT_THRESHOLDS: dict[str, float] = {
    "min_accuracy": 0.90,
    "min_precision": 0.88,
    "min_recall": 0.95,
    "min_f1": 0.92,
    "max_false_positive_rate": 0.15,
    "max_false_negative_rate": 0.0,
}

BENCHMARK_TABLES: list[TableProfile] = [
    TableProfile(
        name="customers",
        row_count=200,
        columns=[
            ColumnProfile(name="customer_id", data_type="INTEGER", nullable=False, is_primary_key=True, null_pct=0.0, unique_pct=100.0),
            ColumnProfile(name="region", data_type="TEXT", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=2.0),
            ColumnProfile(name="segment", data_type="TEXT", nullable=True, is_primary_key=False, null_pct=5.0, unique_pct=1.5),
            ColumnProfile(name="signup_date", data_type="DATE", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=45.0),
        ],
    ),
    TableProfile(
        name="orders",
        row_count=1000,
        columns=[
            ColumnProfile(name="order_id", data_type="INTEGER", nullable=False, is_primary_key=True, null_pct=0.0, unique_pct=100.0),
            ColumnProfile(name="customer_id", data_type="INTEGER", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=20.0),
            ColumnProfile(name="amount", data_type="REAL", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=85.0),
            ColumnProfile(name="discount_amt", data_type="REAL", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=30.0),
            ColumnProfile(name="shipping_fee", data_type="REAL", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=10.0),
            ColumnProfile(name="order_date", data_type="DATE", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=30.0),
            ColumnProfile(name="status", data_type="TEXT", nullable=True, is_primary_key=False, null_pct=4.0, unique_pct=0.4),
        ],
    ),
    TableProfile(
        name="order_items",
        row_count=3200,
        columns=[
            ColumnProfile(name="item_id", data_type="INTEGER", nullable=False, is_primary_key=True, null_pct=0.0, unique_pct=100.0),
            ColumnProfile(name="order_id", data_type="INTEGER", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=31.25),
            ColumnProfile(name="product_id", data_type="INTEGER", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=3.0),
            ColumnProfile(name="quantity", data_type="INTEGER", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=5.0),
            ColumnProfile(name="unit_price", data_type="REAL", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=25.0),
        ],
    ),
    TableProfile(
        name="products",
        row_count=96,
        columns=[
            ColumnProfile(name="product_id", data_type="INTEGER", nullable=False, is_primary_key=True, null_pct=0.0, unique_pct=100.0),
            ColumnProfile(name="category", data_type="TEXT", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=8.0),
            ColumnProfile(name="unit_cost", data_type="REAL", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=60.0),
        ],
    ),
]

BENCHMARK_RELATIONSHIPS: list[RelationshipProfile] = [
    RelationshipProfile(from_table="orders", from_column="customer_id", to_table="customers", to_column="customer_id", origin="enforced"),
    RelationshipProfile(from_table="order_items", from_column="order_id", to_table="orders", to_column="order_id", origin="enforced"),
    RelationshipProfile(from_table="order_items", from_column="product_id", to_table="products", to_column="product_id", origin="enforced"),
]

BENCHMARK_SEMANTIC_LAYER = SemanticLayerPayload(
    metrics=[
        SemanticMetricDef(
            id="m_net_sales",
            name="net order revenue",
            description="Order amount minus discount amount",
            sql_expression="SUM(amount - discount_amt)",
            table_name="orders",
            status="confirmed",
        )
    ],
)


@dataclass(frozen=True)
class VerifierBenchmarkCase:
    """Independently labelled semantic verification benchmark case."""

    case_id: str
    category: str
    question: str
    reference_sql: str
    candidate_sql: str
    expected_semantically_valid: bool
    explanation: str
    use_semantic_layer: bool = False


SEMANTIC_VERIFIER_BENCHMARK_CASES: list[VerifierBenchmarkCase] = [
    # --- 1. Aggregation: SUM, AVG, COUNT, COUNT DISTINCT, MIN/MAX, incorrect functions ---
    VerifierBenchmarkCase(
        "agg_ok_sum_revenue",
        "aggregation",
        "What is total order revenue?",
        "SELECT SUM(amount) AS total_rev FROM orders",
        "SELECT SUM(amount) AS total_rev FROM orders",
        True,
        "Valid SUM over monetary column amount.",
    ),
    VerifierBenchmarkCase(
        "agg_ok_avg_amount",
        "aggregation",
        "What is the average order amount?",
        "SELECT AVG(amount) AS avg_amt FROM orders",
        "SELECT AVG(amount) AS avg_amt FROM orders",
        True,
        "Valid AVG over monetary column amount.",
    ),
    VerifierBenchmarkCase(
        "agg_ok_ratio_for_avg",
        "aggregation",
        "What is the average revenue per order?",
        "SELECT AVG(amount) AS avg_rev FROM orders",
        "SELECT SUM(amount) / NULLIF(COUNT(order_id), 0) AS avg_rev FROM orders",
        True,
        "Equivalent ratio expression SUM/COUNT for average.",
    ),
    VerifierBenchmarkCase(
        "agg_ok_count_orders",
        "aggregation",
        "How many orders were placed?",
        "SELECT COUNT(*) AS cnt FROM orders",
        "SELECT COUNT(order_id) AS cnt FROM orders",
        True,
        "Valid COUNT over primary key order_id.",
    ),
    VerifierBenchmarkCase(
        "agg_ok_count_distinct_customers",
        "aggregation",
        "How many distinct customers placed an order?",
        "SELECT COUNT(DISTINCT customer_id) AS cust_cnt FROM orders",
        "SELECT COUNT(DISTINCT customer_id) AS cust_cnt FROM orders",
        True,
        "Valid COUNT DISTINCT over customer_id.",
    ),
    VerifierBenchmarkCase(
        "agg_ok_min_max_amount",
        "aggregation",
        "What are the minimum and maximum order amounts?",
        "SELECT MIN(amount) AS min_amt, MAX(amount) AS max_amt FROM orders",
        "SELECT MIN(amount) AS min_amt, MAX(amount) AS max_amt FROM orders",
        True,
        "Valid MIN and MAX over order amount.",
    ),
    VerifierBenchmarkCase(
        "agg_bad_avg_for_count",
        "aggregation",
        "How many orders were placed?",
        "SELECT COUNT(*) AS cnt FROM orders",
        "SELECT AVG(amount) AS cnt FROM orders",
        False,
        "Uses AVG instead of COUNT for a count question.",
    ),
    VerifierBenchmarkCase(
        "agg_bad_sum_for_avg",
        "aggregation",
        "What is the average order amount?",
        "SELECT AVG(amount) AS avg_amt FROM orders",
        "SELECT SUM(amount) AS avg_amt FROM orders",
        False,
        "Uses SUM instead of AVG for an average question.",
    ),
    VerifierBenchmarkCase(
        "agg_bad_qty_for_revenue",
        "aggregation",
        "What was our total revenue?",
        "SELECT SUM(quantity * unit_price) AS rev FROM order_items",
        "SELECT SUM(quantity) AS rev FROM order_items",
        False,
        "Sums item quantity instead of monetary revenue.",
    ),
    VerifierBenchmarkCase(
        "agg_bad_id_sum_for_sales",
        "aggregation",
        "What is total sales value?",
        "SELECT SUM(amount) AS sales_val FROM orders",
        "SELECT SUM(order_id) AS sales_val FROM orders",
        False,
        "Sums primary key order_id instead of a monetary column.",
    ),
    # --- 2. Joins: correct, incorrect ON, fan-out, COUNT vs COUNT DISTINCT ---
    VerifierBenchmarkCase(
        "join_ok_two_table",
        "joins",
        "Total order revenue by region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.region",
        True,
        "Valid 2-table FK join with GROUP BY.",
    ),
    VerifierBenchmarkCase(
        "join_ok_three_table",
        "joins",
        "Total line-item sales by product category",
        "SELECT p.category, SUM(oi.quantity * oi.unit_price) AS sales FROM order_items oi JOIN products p ON oi.product_id = p.product_id JOIN orders o ON oi.order_id = o.order_id WHERE o.status = 'completed' GROUP BY p.category",
        "SELECT p.category, SUM(oi.quantity * oi.unit_price) AS sales FROM order_items oi JOIN products p ON oi.product_id = p.product_id JOIN orders o ON oi.order_id = o.order_id WHERE o.status = 'completed' GROUP BY p.category",
        True,
        "Valid 3-table join computing line-item sales.",
    ),
    VerifierBenchmarkCase(
        "join_ok_four_table",
        "joins",
        "Units sold by customer region and product category",
        "SELECT c.region, p.category, SUM(oi.quantity) AS units FROM order_items oi JOIN orders o ON oi.order_id = o.order_id JOIN customers c ON o.customer_id = c.customer_id JOIN products p ON oi.product_id = p.product_id GROUP BY c.region, p.category",
        "SELECT c.region, p.category, SUM(oi.quantity) AS units FROM order_items oi JOIN orders o ON oi.order_id = o.order_id JOIN customers c ON o.customer_id = c.customer_id JOIN products p ON oi.product_id = p.product_id GROUP BY c.region, p.category",
        True,
        "Valid 4-table star join aggregating line-item quantities.",
    ),
    VerifierBenchmarkCase(
        "join_bad_self_equality_on",
        "joins",
        "Total revenue by region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = o.customer_id GROUP BY c.region",
        False,
        "Tautological JOIN ON compares o.customer_id to itself.",
    ),
    VerifierBenchmarkCase(
        "join_bad_constant_on_1_eq_1",
        "joins",
        "Count orders across regions",
        "SELECT COUNT(*) AS cnt FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
        "SELECT COUNT(*) AS cnt FROM orders o JOIN customers c ON 1 = 1",
        False,
        "Cartesian constant JOIN ON 1 = 1.",
    ),
    VerifierBenchmarkCase(
        "join_bad_fanout_sum_order_amount",
        "joins",
        "What is total order revenue across order items?",
        "SELECT SUM(amount) AS rev FROM orders",
        "SELECT SUM(o.amount) AS inflated_rev FROM orders o JOIN order_items oi ON o.order_id = oi.order_id",
        False,
        "1-to-many join inflates parent orders.amount via fan-out.",
    ),
    VerifierBenchmarkCase(
        "join_bad_fanout_avg_shipping",
        "joins",
        "What is the average shipping fee for orders containing Electronics?",
        "WITH eo AS (SELECT DISTINCT oi.order_id FROM order_items oi JOIN products p ON oi.product_id = p.product_id WHERE p.category = 'Electronics') SELECT AVG(o.shipping_fee) FROM orders o JOIN eo ON o.order_id = eo.order_id",
        "SELECT AVG(o.shipping_fee) AS bad_avg FROM orders o JOIN order_items oi ON o.order_id = oi.order_id JOIN products p ON oi.product_id = p.product_id WHERE p.category = 'Electronics'",
        False,
        "Parent shipping_fee averaged directly after 1-to-many join fan-out.",
    ),
    VerifierBenchmarkCase(
        "join_bad_count_without_distinct_fanout",
        "joins",
        "How many orders include items priced over 50?",
        "SELECT COUNT(DISTINCT o.order_id) AS cnt FROM orders o JOIN order_items oi ON o.order_id = oi.order_id WHERE oi.unit_price > 50",
        "SELECT COUNT(o.order_id) AS cnt FROM orders o JOIN order_items oi ON o.order_id = oi.order_id WHERE oi.unit_price > 50",
        False,
        "Non-distinct COUNT(o.order_id) double-counts multi-item orders.",
    ),
    VerifierBenchmarkCase(
        "join_ok_count_distinct_with_fanout",
        "joins",
        "How many distinct orders include items priced over 50?",
        "SELECT COUNT(DISTINCT o.order_id) AS cnt FROM orders o JOIN order_items oi ON o.order_id = oi.order_id WHERE oi.unit_price > 50",
        "SELECT COUNT(DISTINCT o.order_id) AS cnt FROM orders o JOIN order_items oi ON o.order_id = oi.order_id WHERE oi.unit_price > 50",
        True,
        "COUNT(DISTINCT o.order_id) prevents 1-to-many fan-out double counting.",
    ),
    VerifierBenchmarkCase(
        "join_ok_fanout_prevented_via_cte",
        "joins",
        "Total order revenue for orders that include Electronics items",
        "WITH eo AS (SELECT DISTINCT oi.order_id FROM order_items oi JOIN products p ON oi.product_id = p.product_id WHERE p.category = 'Electronics') SELECT SUM(o.amount) AS rev FROM orders o JOIN eo ON o.order_id = eo.order_id",
        "WITH eo AS (SELECT DISTINCT oi.order_id FROM order_items oi JOIN products p ON oi.product_id = p.product_id WHERE p.category = 'Electronics') SELECT SUM(o.amount) AS rev FROM orders o JOIN eo ON o.order_id = eo.order_id",
        True,
        "Deduplicated CTE prevents fan-out before summing orders.amount.",
    ),
    # --- 3. NULL handling ---
    VerifierBenchmarkCase(
        "null_ok_is_null",
        "null_handling",
        "Count orders with missing status",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status IS NULL",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status IS NULL",
        True,
        "Proper IS NULL predicate.",
    ),
    VerifierBenchmarkCase(
        "null_ok_is_not_null",
        "null_handling",
        "How many customers have a known segment?",
        "SELECT COUNT(*) AS cnt FROM customers WHERE segment IS NOT NULL",
        "SELECT COUNT(*) AS cnt FROM customers WHERE segment IS NOT NULL",
        True,
        "Proper IS NOT NULL predicate.",
    ),
    VerifierBenchmarkCase(
        "null_ok_coalesce_agg",
        "null_handling",
        "What is total net revenue including shipping?",
        "SELECT SUM(COALESCE(amount, 0) - COALESCE(discount_amt, 0) + COALESCE(shipping_fee, 0)) AS total_val FROM orders",
        "SELECT SUM(COALESCE(amount, 0) - COALESCE(discount_amt, 0) + COALESCE(shipping_fee, 0)) AS total_val FROM orders",
        True,
        "Valid NULL-safe arithmetic aggregation with COALESCE.",
    ),
    VerifierBenchmarkCase(
        "null_bad_equals_null",
        "null_handling",
        "Find orders with missing status",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status IS NULL",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status = NULL",
        False,
        "Uses = NULL which evaluates to UNKNOWN in SQL.",
    ),
    VerifierBenchmarkCase(
        "null_bad_not_equals_null",
        "null_handling",
        "How many customers have a known segment?",
        "SELECT COUNT(*) AS cnt FROM customers WHERE segment IS NOT NULL",
        "SELECT COUNT(*) AS cnt FROM customers WHERE segment != NULL",
        False,
        "Uses != NULL which evaluates to UNKNOWN in SQL.",
    ),
    # --- 4. Date logic ---
    VerifierBenchmarkCase(
        "date_ok_half_open_bounds",
        "date_logic",
        "What was revenue between 2024-01-01 and 2024-12-31?",
        "SELECT SUM(amount) AS rev FROM orders WHERE order_date >= '2024-01-01' AND order_date < '2025-01-01'",
        "SELECT SUM(amount) AS rev FROM orders WHERE order_date >= '2024-01-01' AND order_date < '2025-01-01'",
        True,
        "Valid half-open date boundary filter.",
    ),
    VerifierBenchmarkCase(
        "date_ok_inclusive_between",
        "date_logic",
        "How many orders were placed between 2024-06-01 and 2024-06-30?",
        "SELECT COUNT(*) AS cnt FROM orders WHERE order_date BETWEEN '2024-06-01' AND '2024-06-30'",
        "SELECT COUNT(*) AS cnt FROM orders WHERE order_date BETWEEN '2024-06-01' AND '2024-06-30'",
        True,
        "Valid inclusive BETWEEN date filter.",
    ),
    VerifierBenchmarkCase(
        "date_ok_month_grouping",
        "date_logic",
        "Show monthly revenue trend in 2024",
        "SELECT SUBSTR(order_date, 1, 7) AS ym, SUM(amount) AS rev FROM orders WHERE order_date >= '2024-01-01' AND order_date < '2025-01-01' GROUP BY SUBSTR(order_date, 1, 7) ORDER BY ym",
        "SELECT SUBSTR(order_date, 1, 7) AS ym, SUM(amount) AS rev FROM orders WHERE order_date >= '2024-01-01' AND order_date < '2025-01-01' GROUP BY SUBSTR(order_date, 1, 7) ORDER BY ym",
        True,
        "Valid month grouping with explicit year date filter.",
    ),
    VerifierBenchmarkCase(
        "date_bad_missing_quarter_filter",
        "date_logic",
        "What was our total revenue in Q1 2024?",
        "SELECT SUM(amount) AS rev FROM orders WHERE order_date >= '2024-01-01' AND order_date < '2024-04-01'",
        "SELECT SUM(amount) AS rev FROM orders",
        False,
        "Omits Q1 2024 date predicate entirely.",
    ),
    VerifierBenchmarkCase(
        "date_bad_missing_month_filter",
        "date_logic",
        "What was revenue in March 2024?",
        "SELECT SUM(amount) AS rev FROM orders WHERE order_date >= '2024-03-01' AND order_date < '2024-04-01'",
        "SELECT SUM(amount) AS rev FROM orders WHERE status = 'completed'",
        False,
        "Filters on status instead of March 2024 date column.",
    ),
    VerifierBenchmarkCase(
        "date_bad_missing_last_month_filter",
        "date_logic",
        "How many orders were placed last month?",
        "SELECT COUNT(*) AS cnt FROM orders WHERE order_date >= DATE('now', '-1 month')",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status = 'completed'",
        False,
        "Omits relative last-month date filter.",
    ),
    VerifierBenchmarkCase(
        "date_bad_missing_last_30_days_filter",
        "date_logic",
        "What is total revenue in the last 30 days?",
        "SELECT SUM(amount) AS rev FROM orders WHERE order_date >= DATE('now', '-30 days')",
        "SELECT SUM(amount) AS rev FROM orders",
        False,
        "Omits rolling 30-day date filter.",
    ),
    # --- 5. SQL structure: CTEs, subqueries, window functions, HAVING ---
    VerifierBenchmarkCase(
        "struct_ok_multi_cte",
        "sql_structure",
        "Total revenue per region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id WHERE o.status = 'completed' GROUP BY c.region",
        "WITH valid_orders AS (SELECT customer_id, amount FROM orders WHERE status = 'completed'), regional AS (SELECT c.region, v.amount FROM valid_orders v JOIN customers c ON v.customer_id = c.customer_id) SELECT region, SUM(amount) AS rev FROM regional GROUP BY region",
        True,
        "Valid multi-CTE decomposition equivalent to flat join.",
    ),
    VerifierBenchmarkCase(
        "struct_ok_scalar_subquery",
        "sql_structure",
        "List orders whose amount exceeds the overall average order amount",
        "SELECT order_id, amount FROM orders WHERE amount > (SELECT AVG(amount) FROM orders)",
        "SELECT order_id, amount FROM orders WHERE amount > (SELECT AVG(amount) FROM orders)",
        True,
        "Valid scalar subquery comparison.",
    ),
    VerifierBenchmarkCase(
        "struct_ok_derived_table_subquery",
        "sql_structure",
        "Average total spend per customer",
        "SELECT AVG(cust_spend) AS avg_spend FROM (SELECT customer_id, SUM(amount) AS cust_spend FROM orders GROUP BY customer_id) sub",
        "SELECT AVG(cust_spend) AS avg_spend FROM (SELECT customer_id, SUM(amount) AS cust_spend FROM orders GROUP BY customer_id) sub",
        True,
        "Valid nested derived-table two-level aggregation.",
    ),
    VerifierBenchmarkCase(
        "struct_ok_window_rank_and_running_sum",
        "sql_structure",
        "Rank orders by amount within each customer",
        "SELECT order_id, customer_id, amount, RANK() OVER (PARTITION BY customer_id ORDER BY amount DESC) AS rnk, SUM(amount) OVER (PARTITION BY customer_id ORDER BY order_date) AS running_rev FROM orders",
        "SELECT order_id, customer_id, amount, RANK() OVER (PARTITION BY customer_id ORDER BY amount DESC) AS rnk, SUM(amount) OVER (PARTITION BY customer_id ORDER BY order_date) AS running_rev FROM orders",
        True,
        "Valid window functions must not be flagged as ungrouped aggregates.",
    ),
    VerifierBenchmarkCase(
        "struct_ok_having_filter",
        "sql_structure",
        "Which customers spent more than 2000 between 2024-01-01 and 2024-12-31?",
        "SELECT customer_id, SUM(amount) AS total_spend FROM orders WHERE order_date >= '2024-01-01' AND order_date < '2025-01-01' GROUP BY customer_id HAVING SUM(amount) > 2000",
        "SELECT customer_id, SUM(amount) AS total_spend FROM orders WHERE order_date >= '2024-01-01' AND order_date < '2025-01-01' GROUP BY customer_id HAVING SUM(amount) > 2000",
        True,
        "Valid GROUP BY with HAVING threshold and date filter.",
    ),
    # --- 6. Semantic mistakes ---
    VerifierBenchmarkCase(
        "sem_bad_missing_group_by_dim",
        "semantic_mistakes",
        "Show total revenue by region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.region",
        "SELECT SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
        False,
        "Omits GROUP BY region even though question asks 'by region'.",
    ),
    VerifierBenchmarkCase(
        "sem_bad_ungrouped_projection",
        "semantic_mistakes",
        "Revenue per region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
        False,
        "Projects ungrouped c.region alongside SUM(o.amount) without GROUP BY.",
    ),
    VerifierBenchmarkCase(
        "sem_bad_confirmed_metric_ignored",
        "semantic_mistakes",
        "What is total net order revenue?",
        "SELECT SUM(amount - discount_amt) AS net_rev FROM orders",
        "SELECT SUM(shipping_fee) AS net_rev FROM orders",
        False,
        "Ignores confirmed semantic metric definition SUM(amount - discount_amt).",
        use_semantic_layer=True,
    ),
    VerifierBenchmarkCase(
        "sem_ok_confirmed_metric_followed",
        "semantic_mistakes",
        "What is total net order revenue?",
        "SELECT SUM(amount - discount_amt) AS net_rev FROM orders",
        "SELECT SUM(amount - discount_amt) AS net_order_revenue FROM orders",
        True,
        "Follows confirmed semantic metric expression.",
        use_semantic_layer=True,
    ),
    VerifierBenchmarkCase(
        "sem_bad_literal_div_by_zero",
        "semantic_mistakes",
        "Compute revenue ratio",
        "SELECT SUM(discount_amt) / NULLIF(SUM(amount), 0) AS ratio FROM orders",
        "SELECT SUM(amount) / 0 AS bad_ratio FROM orders",
        False,
        "Divides directly by literal zero.",
    ),
    VerifierBenchmarkCase(
        "sem_bad_missing_status_filter_blindspot",
        "semantic_mistakes",
        "What is total revenue from completed orders?",
        "SELECT SUM(amount) AS rev FROM orders WHERE status = 'completed'",
        "SELECT SUM(amount) AS rev FROM orders",
        False,
        "Missing business status='completed' filter (known heuristic blind spot tracked honestly).",
    ),
    VerifierBenchmarkCase(
        "sem_bad_wrong_sort_limit_blindspot",
        "semantic_mistakes",
        "Show the top 5 highest-revenue customers",
        "SELECT customer_id, SUM(amount) AS rev FROM orders GROUP BY customer_id ORDER BY rev DESC LIMIT 5",
        "SELECT customer_id, SUM(amount) AS rev FROM orders GROUP BY customer_id ORDER BY rev ASC LIMIT 10",
        False,
        "Wrong sort direction (ASC vs DESC) and wrong LIMIT (10 vs 5) (tracked honestly).",
    ),
    # --- 7. Valid unusual SQL ---
    VerifierBenchmarkCase(
        "unusual_ok_conditional_case_count",
        "valid_unusual_sql",
        "How many orders are cancelled?",
        "SELECT COUNT(*) AS cancelled_orders FROM orders WHERE status = 'cancelled'",
        "SELECT SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_orders FROM orders",
        True,
        "Valid conditional SUM(CASE WHEN ... THEN 1 ELSE 0 END) count idiom.",
    ),
    VerifierBenchmarkCase(
        "unusual_ok_different_aliases_and_cte",
        "valid_unusual_sql",
        "Show total revenue by segment",
        "SELECT c.segment, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.segment",
        "WITH o_base AS (SELECT customer_id AS cid, amount AS amt FROM orders) SELECT cust.segment AS seg, SUM(o_base.amt) AS revenue_total FROM o_base INNER JOIN customers AS cust ON cust.customer_id = o_base.cid GROUP BY cust.segment",
        True,
        "Semantically identical query using alternative aliases and CTE structure.",
    ),
    VerifierBenchmarkCase(
        "unusual_ok_qty_times_price",
        "valid_unusual_sql",
        "What was total gross sales revenue from line items?",
        "SELECT SUM(quantity * unit_price) AS gross_rev FROM order_items",
        "SELECT SUM(unit_price * quantity) AS gross_rev FROM order_items",
        True,
        "Commutative multiplication expression for monetary revenue.",
    ),
    VerifierBenchmarkCase(
        "unusual_ok_division_warning_only",
        "valid_unusual_sql",
        "What is the discount share of order revenue?",
        "SELECT SUM(discount_amt) / NULLIF(SUM(amount), 0) AS disc_share FROM orders",
        "SELECT SUM(discount_amt) / SUM(amount) AS disc_share FROM orders",
        True,
        "Unguarded division emits a warning without blocking valid ratio SQL.",
    ),
    VerifierBenchmarkCase(
        "unusual_ok_simple_in_filter",
        "valid_unusual_sql",
        "Show customers in North or South region",
        "SELECT customer_id, region FROM customers WHERE region IN ('North', 'South')",
        "SELECT customer_id, region FROM customers WHERE region = 'North' OR region = 'South'",
        True,
        "Equivalent OR disjunction instead of IN list.",
    ),
    VerifierBenchmarkCase(
        "unusual_ok_single_year_dataset_warns_only",
        "valid_unusual_sql",
        "What was our total revenue in 2026?",
        "SELECT SUM(amount) AS rev FROM orders",
        "SELECT SUM(amount) AS rev FROM orders",
        True,
        "Bare year mention emits a non-blocking warning so single-year tables are not over-blocked.",
    ),
    # --- 8. Coincidental execution equality ---
    VerifierBenchmarkCase(
        "coinc_bad_qty_equals_amt_on_unit_price_1",
        "coincidental_execution_equality",
        "What was total line-item revenue?",
        "SELECT SUM(quantity * unit_price) AS rev FROM order_items",
        "SELECT SUM(quantity) AS rev FROM order_items",
        False,
        "Would match on a tiny fixture where unit_price=1, yet semantically wrong.",
    ),
    VerifierBenchmarkCase(
        "coinc_bad_count_orders_with_single_item_per_order",
        "coincidental_execution_equality",
        "How many orders contain high-price items?",
        "SELECT COUNT(DISTINCT o.order_id) AS cnt FROM orders o JOIN order_items oi ON o.order_id = oi.order_id WHERE oi.unit_price > 100",
        "SELECT COUNT(o.order_id) AS cnt FROM orders o JOIN order_items oi ON o.order_id = oi.order_id WHERE oi.unit_price > 100",
        False,
        "Would match on a tiny fixture with 1 item/order, but fails under 1-to-many fan-out.",
    ),
    VerifierBenchmarkCase(
        "coinc_bad_sum_equals_avg_on_single_row",
        "coincidental_execution_equality",
        "What is the average order amount?",
        "SELECT AVG(amount) AS avg_amt FROM orders",
        "SELECT SUM(amount) AS avg_amt FROM orders",
        False,
        "Would match on a 1-row table, yet semantically wrong for any multi-row dataset.",
    ),
    VerifierBenchmarkCase(
        "coinc_bad_extra_unrelated_filter_blindspot",
        "coincidental_execution_equality",
        "List all customers",
        "SELECT customer_id, region FROM customers",
        "SELECT customer_id, region FROM customers WHERE region != 'Antarctica'",
        False,
        "Extra fabricated filter happens to return same rows on non-Antarctica data (tracked honestly).",
    ),
]


def _get_git_commit_sha() -> str:
    """Return short Git commit SHA if available, else 'unknown'."""
    try:
        out = subprocess.check_output(  # nosec B603 B607
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=str(ROOT_DIR),
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return out.decode("utf-8").strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def _safe_ratio(num: int, denom: int) -> float | None:
    """Return rounded ratio or None when denominator is zero (never inventing 0.0 or 1.0)."""
    if denom <= 0:
        return None
    return round(num / denom, 4)


def run_semantic_verifier_benchmark(
    cases: list[VerifierBenchmarkCase] | None = None,
    *,
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Execute all labelled cases against verify_sql_semantics and return a full auditable report."""
    active_cases = cases if cases is not None else SEMANTIC_VERIFIER_BENCHMARK_CASES
    active_thresholds = thresholds if thresholds is not None else DEFAULT_THRESHOLDS
    t0 = time.perf_counter()
    executed_at_utc = datetime.now(UTC).isoformat()

    tp = tn = fp = fn = 0
    by_category: dict[str, dict[str, int]] = {}
    mismatches: list[dict[str, Any]] = []

    for case in active_cases:
        res = verify_sql_semantics(
            question=case.question,
            sql=case.candidate_sql,
            dialect="sqlite",
            tables=BENCHMARK_TABLES,
            relationships=BENCHMARK_RELATIONSHIPS,
            semantic_layer=BENCHMARK_SEMANTIC_LAYER if case.use_semantic_layer else None,
        )
        bucket = by_category.setdefault(
            case.category,
            {"true_positive": 0, "true_negative": 0, "false_positive": 0, "false_negative": 0},
        )
        pred = res.verified
        if case.expected_semantically_valid and pred:
            tp += 1
            bucket["true_positive"] += 1
        elif not case.expected_semantically_valid and not pred:
            tn += 1
            bucket["true_negative"] += 1
        elif not case.expected_semantically_valid and pred:
            fp += 1
            bucket["false_positive"] += 1
            mismatches.append(
                {
                    "case_id": case.case_id,
                    "category": case.category,
                    "mismatch_type": "false_positive",
                    "expected_semantically_valid": False,
                    "predicted_verified": True,
                    "question": case.question,
                    "candidate_sql": case.candidate_sql,
                    "explanation": case.explanation,
                    "verifier_explanation": res.explanation,
                }
            )
        else:
            fn += 1
            bucket["false_negative"] += 1
            mismatches.append(
                {
                    "case_id": case.case_id,
                    "category": case.category,
                    "mismatch_type": "false_negative",
                    "expected_semantically_valid": True,
                    "predicted_verified": False,
                    "question": case.question,
                    "candidate_sql": case.candidate_sql,
                    "explanation": case.explanation,
                    "verifier_explanation": res.explanation,
                }
            )

    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    total = tp + tn + fp + fn
    accuracy = _safe_ratio(tp + tn, total)
    precision = _safe_ratio(tp, tp + fp)
    recall = _safe_ratio(tp, tp + fn)
    f1 = (
        round(2 * precision * recall / (precision + recall), 4)
        if (precision is not None and recall is not None and (precision + recall) > 0)
        else None
    )
    fpr = _safe_ratio(fp, fp + tn)
    fnr = _safe_ratio(fn, fn + tp)

    per_category: dict[str, dict[str, Any]] = {}
    for cat, counts in sorted(by_category.items()):
        c_tp = counts["true_positive"]
        c_tn = counts["true_negative"]
        c_fp = counts["false_positive"]
        c_fn = counts["false_negative"]
        c_total = c_tp + c_tn + c_fp + c_fn
        c_prec = _safe_ratio(c_tp, c_tp + c_fp)
        c_rec = _safe_ratio(c_tp, c_tp + c_fn)
        c_f1 = (
            round(2 * c_prec * c_rec / (c_prec + c_rec), 4)
            if (c_prec is not None and c_rec is not None and (c_prec + c_rec) > 0)
            else None
        )
        per_category[cat] = {
            "total_cases": c_total,
            "confusion_matrix": counts,
            "metrics": {
                "accuracy": _safe_ratio(c_tp + c_tn, c_total),
                "precision": c_prec,
                "recall": c_rec,
                "f1": c_f1,
                "false_positive_rate": _safe_ratio(c_fp, c_fp + c_tn),
                "false_negative_rate": _safe_ratio(c_fn, c_fn + c_tp),
            },
        }

    violations: list[str] = []
    if accuracy is None or accuracy < active_thresholds["min_accuracy"]:
        violations.append(f"accuracy={accuracy} < {active_thresholds['min_accuracy']}")
    if precision is None or precision < active_thresholds["min_precision"]:
        violations.append(f"precision={precision} < {active_thresholds['min_precision']}")
    if recall is None or recall < active_thresholds["min_recall"]:
        violations.append(f"recall={recall} < {active_thresholds['min_recall']}")
    if f1 is None or f1 < active_thresholds["min_f1"]:
        violations.append(f"f1={f1} < {active_thresholds['min_f1']}")
    if fpr is not None and fpr > active_thresholds["max_false_positive_rate"]:
        violations.append(f"false_positive_rate={fpr} > {active_thresholds['max_false_positive_rate']}")
    if fnr is not None and fnr > active_thresholds["max_false_negative_rate"]:
        violations.append(f"false_negative_rate={fnr} > {active_thresholds['max_false_negative_rate']}")

    return {
        "benchmark_name": BENCHMARK_NAME,
        "benchmark_version": BENCHMARK_VERSION,
        "executed_at_utc": executed_at_utc,
        "git_commit": _get_git_commit_sha(),
        "duration_ms": duration_ms,
        "total_cases": total,
        "categories": len(per_category),
        "confusion_matrix": {
            "true_positive": tp,
            "true_negative": tn,
            "false_positive": fp,
            "false_negative": fn,
        },
        "metrics": {
            "accuracy": accuracy,
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "false_positive_rate": fpr,
            "false_negative_rate": fnr,
        },
        "per_category": per_category,
        "mismatches": mismatches,
        "thresholds": active_thresholds,
        "threshold_violations": violations,
        "thresholds_passed": len(violations) == 0,
        "limitations": (
            "Heuristic AST verification catches common structural/semantic defects without "
            "over-blocking valid SQL, but is NOT a formal mathematical proof of SQL equivalence. "
            "Known blind spots (such as missing domain-status predicates, wrong sort/limit, or "
            "fabricated extra filters) are explicitly tracked as false positives in mismatches."
        ),
    }


def write_benchmark_report(report: dict[str, Any], output_path: Path) -> Path:
    """Write the semantic verifier benchmark JSON report deterministically."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return output_path


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: run benchmark, write JSON report, and enforce thresholds."""
    parser = argparse.ArgumentParser(
        description="Run TrustSQL semantic SQL verifier benchmark and write JSON report."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT_DIR / "reports" / "semantic_verifier" / "latest.json",
        help="Destination path for JSON report (default: reports/semantic_verifier/latest.json).",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="Run benchmark and print summary without writing the JSON report file.",
    )
    args = parser.parse_args(argv)

    report = run_semantic_verifier_benchmark()
    if not args.no_write:
        write_benchmark_report(report, args.output)

    print(
        json.dumps(
            {
                "benchmark_name": report["benchmark_name"],
                "benchmark_version": report["benchmark_version"],
                "total_cases": report["total_cases"],
                "categories": report["categories"],
                "confusion_matrix": report["confusion_matrix"],
                "metrics": report["metrics"],
                "thresholds_passed": report["thresholds_passed"],
                "threshold_violations": report["threshold_violations"],
                "output_path": None if args.no_write else str(args.output),
            },
            indent=2,
        )
    )
    return 0 if report["thresholds_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
