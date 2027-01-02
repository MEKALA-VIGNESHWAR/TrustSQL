"""Expanded 38-case labelled precision/recall benchmark for heuristic semantic SQL verification."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.semantic_verifier import verify_sql_semantics
from app.schemas.schema import ColumnProfile, RelationshipProfile, TableProfile
from app.schemas.semantic import SemanticLayerPayload, SemanticMetricDef

_TABLES = [
    TableProfile(
        name="customers",
        row_count=200,
        columns=[
            ColumnProfile(name="customer_id", data_type="INTEGER", nullable=False, is_primary_key=True, null_pct=0.0, unique_pct=100.0),
            ColumnProfile(name="region", data_type="TEXT", nullable=False, is_primary_key=False, null_pct=0.0, unique_pct=2.0),
            ColumnProfile(name="segment", data_type="TEXT", nullable=True, is_primary_key=False, null_pct=5.0, unique_pct=1.5),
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

_RELATIONSHIPS = [
    RelationshipProfile(from_table="orders", from_column="customer_id", to_table="customers", to_column="customer_id", origin="enforced"),
    RelationshipProfile(from_table="order_items", from_column="order_id", to_table="orders", to_column="order_id", origin="enforced"),
    RelationshipProfile(from_table="order_items", from_column="product_id", to_table="products", to_column="product_id", origin="enforced"),
]

_SEMANTIC_LAYER = SemanticLayerPayload(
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
class VerifierCase:
    """Independently labelled semantic verification test case."""

    case_id: str
    category: str
    question: str
    sql: str
    expected_verified: bool
    use_semantic_layer: bool = False


_LABELLED_CASES: list[VerifierCase] = [
    # 1. Simple filtering
    VerifierCase(
        "ok_simple_filter",
        "simple_filtering",
        "List completed orders with amount above 500",
        "SELECT order_id, amount FROM orders WHERE status = 'completed' AND amount > 500",
        True,
    ),
    VerifierCase(
        "ok_simple_in_filter",
        "simple_filtering",
        "Show customers in North or South region",
        "SELECT customer_id, region FROM customers WHERE region IN ('North', 'South')",
        True,
    ),
    # 2. Multi-table joins (2, 3, and 4 tables)
    VerifierCase(
        "ok_two_table_join",
        "multi_table_joins",
        "Total order revenue by region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.region",
        True,
    ),
    VerifierCase(
        "ok_three_table_join",
        "multi_table_joins",
        "Total line-item sales by product category",
        "SELECT p.category, SUM(oi.quantity * oi.unit_price) AS sales FROM order_items oi JOIN products p ON oi.product_id = p.product_id JOIN orders o ON oi.order_id = o.order_id WHERE o.status = 'completed' GROUP BY p.category",
        True,
    ),
    VerifierCase(
        "ok_four_table_join",
        "multi_table_joins",
        "Units sold by customer region and product category",
        "SELECT c.region, p.category, SUM(oi.quantity) AS units FROM order_items oi JOIN orders o ON oi.order_id = o.order_id JOIN customers c ON o.customer_id = c.customer_id JOIN products p ON oi.product_id = p.product_id GROUP BY c.region, p.category",
        True,
    ),
    # 3. Join fan-out errors (1-to-many parent aggregation inflation)
    VerifierCase(
        "bad_fanout_sum_order_amount",
        "join_fanout",
        "What is total order revenue across order items?",
        "SELECT SUM(o.amount) AS inflated_rev FROM orders o JOIN order_items oi ON o.order_id = oi.order_id",
        False,
    ),
    VerifierCase(
        "bad_fanout_avg_shipping",
        "join_fanout",
        "What is the average shipping fee for orders containing Electronics?",
        "SELECT AVG(o.shipping_fee) AS bad_avg FROM orders o JOIN order_items oi ON o.order_id = oi.order_id JOIN products p ON oi.product_id = p.product_id WHERE p.category = 'Electronics'",
        False,
    ),
    VerifierCase(
        "ok_fanout_avoided_via_cte",
        "join_fanout",
        "Total order revenue for orders that include Electronics items",
        "WITH elec_orders AS (SELECT DISTINCT oi.order_id FROM order_items oi JOIN products p ON oi.product_id = p.product_id WHERE p.category = 'Electronics') SELECT SUM(o.amount) AS rev FROM orders o JOIN elec_orders eo ON o.order_id = eo.order_id",
        True,
    ),
    # 4. Wrong monetary/metric column aggregations
    VerifierCase(
        "bad_qty_for_revenue",
        "wrong_metric_column",
        "What was our total revenue?",
        "SELECT SUM(quantity) AS total_rev FROM order_items",
        False,
    ),
    VerifierCase(
        "bad_id_sum_for_sales",
        "wrong_metric_column",
        "What is total sales value?",
        "SELECT SUM(order_id) AS sales_val FROM orders",
        False,
    ),
    VerifierCase(
        "ok_qty_times_price_for_revenue",
        "wrong_metric_column",
        "What was total gross sales revenue from line items?",
        "SELECT SUM(quantity * unit_price) AS gross_rev FROM order_items",
        True,
    ),
    # 5. COUNT vs COUNT(DISTINCT ...) under fan-out
    VerifierCase(
        "bad_count_orders_with_item_fanout",
        "count_vs_count_distinct",
        "How many orders include items priced over 50?",
        "SELECT COUNT(o.order_id) AS order_cnt FROM orders o JOIN order_items oi ON o.order_id = oi.order_id WHERE oi.unit_price > 50",
        False,
    ),
    VerifierCase(
        "ok_count_distinct_orders_with_items",
        "count_vs_count_distinct",
        "How many distinct orders include items priced over 50?",
        "SELECT COUNT(DISTINCT o.order_id) AS order_cnt FROM orders o JOIN order_items oi ON o.order_id = oi.order_id WHERE oi.unit_price > 50",
        True,
    ),
    # 6. SUM vs AVG vs COUNT function mismatches
    VerifierCase(
        "bad_avg_for_count",
        "aggregation_alignment",
        "How many orders were placed?",
        "SELECT AVG(amount) AS cnt FROM orders",
        False,
    ),
    VerifierCase(
        "bad_sum_for_average",
        "aggregation_alignment",
        "What is the average order amount?",
        "SELECT SUM(amount) AS avg_order FROM orders",
        False,
    ),
    VerifierCase(
        "ok_ratio_for_average",
        "aggregation_alignment",
        "What is the average revenue per order?",
        "SELECT SUM(amount) / NULLIF(COUNT(order_id), 0) AS avg_rev FROM orders",
        True,
    ),
    VerifierCase(
        "ok_avg_function",
        "aggregation_alignment",
        "What is the average order amount?",
        "SELECT AVG(amount) AS avg_amt FROM orders",
        True,
    ),
    # 7. Nullable column pitfalls (`= NULL` / `!= NULL` vs `IS NULL` / `IS NOT NULL`)
    VerifierCase(
        "bad_equals_null",
        "null_handling",
        "Find orders with missing status",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status = NULL",
        False,
    ),
    VerifierCase(
        "bad_not_equals_null",
        "null_handling",
        "How many customers have a known segment?",
        "SELECT COUNT(*) AS cnt FROM customers WHERE segment != NULL",
        False,
    ),
    VerifierCase(
        "ok_is_null",
        "null_handling",
        "Count orders with missing status",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status IS NULL",
        True,
    ),
    # 8. Date filtering & boundary enforcement (including small/single-year dataset non-over-blocking)
    VerifierCase(
        "bad_missing_date_filter_quarter",
        "date_boundaries",
        "What was our total revenue in Q1 2024?",
        "SELECT SUM(amount) AS rev FROM orders",
        False,
    ),
    VerifierCase(
        "bad_missing_date_filter_last_month",
        "date_boundaries",
        "How many orders were placed last month?",
        "SELECT COUNT(*) AS cnt FROM orders WHERE status = 'completed'",
        False,
    ),
    VerifierCase(
        "ok_date_between_boundaries",
        "date_boundaries",
        "What was revenue between 2024-01-01 and 2024-12-31?",
        "SELECT SUM(amount) AS rev FROM orders WHERE order_date >= '2024-01-01' AND order_date < '2025-01-01'",
        True,
    ),
    VerifierCase(
        "ok_single_year_dataset_warns_not_blocks",
        "small_dataset_plausibility",
        "What was our total revenue in 2026?",
        "SELECT SUM(amount) AS rev FROM orders",
        True,
    ),
    # 9. GROUP BY mismatches & ungrouped projections
    VerifierCase(
        "bad_missing_group_by_dimension",
        "group_by_grain",
        "Show total revenue by region",
        "SELECT SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
        False,
    ),
    VerifierCase(
        "bad_ungrouped_projection_mixed_with_agg",
        "group_by_grain",
        "Revenue per region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
        False,
    ),
    VerifierCase(
        "ok_grouped_projection",
        "group_by_grain",
        "Show total revenue by segment",
        "SELECT c.segment, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.segment",
        True,
    ),
    # 10. HAVING conditions
    VerifierCase(
        "ok_having_high_spend_customers",
        "having_clauses",
        "Which customers spent more than 2000 in 2024?",
        "SELECT customer_id, SUM(amount) AS total_spend FROM orders WHERE order_date >= '2024-01-01' AND order_date < '2025-01-01' GROUP BY customer_id HAVING SUM(amount) > 2000",
        True,
    ),
    # 11. CTEs
    VerifierCase(
        "ok_multi_cte_analytics",
        "ctes",
        "Total revenue per region",
        "WITH valid_orders AS (SELECT customer_id, amount FROM orders WHERE status = 'completed'), regional AS (SELECT c.region, v.amount FROM valid_orders v JOIN customers c ON v.customer_id = c.customer_id) SELECT region, SUM(amount) AS rev FROM regional GROUP BY region",
        True,
    ),
    # 12. Nested subqueries
    VerifierCase(
        "ok_nested_subquery_above_avg",
        "subqueries",
        "List orders whose amount exceeds the overall average order amount",
        "SELECT order_id, amount FROM orders WHERE amount > (SELECT AVG(amount) FROM orders)",
        True,
    ),
    # 13. Window functions (must NOT be misflagged as ungrouped top-level aggregates)
    VerifierCase(
        "ok_window_running_total_and_rank",
        "window_functions",
        "Rank orders by amount within each customer",
        "SELECT order_id, customer_id, amount, RANK() OVER (PARTITION BY customer_id ORDER BY amount DESC) AS rnk, SUM(amount) OVER (PARTITION BY customer_id ORDER BY order_date) AS running_rev FROM orders",
        True,
    ),
    # 14. Self-joins / alias collisions & tautological join predicates
    VerifierCase(
        "bad_alias_collision_self_equality",
        "join_predicates",
        "Total revenue by region",
        "SELECT c.region, SUM(o.amount) AS rev FROM orders o JOIN customers c ON o.customer_id = o.customer_id GROUP BY c.region",
        False,
    ),
    VerifierCase(
        "bad_constant_join_on_1_eq_1",
        "join_predicates",
        "Count orders across regions",
        "SELECT COUNT(*) AS cnt FROM orders o JOIN customers c ON 1 = 1",
        False,
    ),
    # 15. Confirmed semantic metric definition mismatch vs compliance
    VerifierCase(
        "bad_confirmed_semantic_metric_ignored",
        "semantic_metric_alignment",
        "What is total net order revenue?",
        "SELECT SUM(shipping_fee) AS net_rev FROM orders",
        False,
        use_semantic_layer=True,
    ),
    VerifierCase(
        "ok_confirmed_semantic_metric_followed",
        "semantic_metric_alignment",
        "What is total net order revenue?",
        "SELECT SUM(amount - discount_amt) AS net_order_revenue FROM orders",
        True,
        use_semantic_layer=True,
    ),
    # 16. Conditional CASE WHEN aggregation (valid SQL that must NOT be over-blocked)
    VerifierCase(
        "ok_conditional_case_count",
        "unusual_valid_expressions",
        "How many orders are cancelled?",
        "SELECT SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_orders FROM orders",
        True,
    ),
    VerifierCase(
        "ok_coalesce_arithmetic_expression",
        "unusual_valid_expressions",
        "What is total net revenue including shipping?",
        "SELECT SUM(COALESCE(amount, 0) - COALESCE(discount_amt, 0) + COALESCE(shipping_fee, 0)) AS total_val FROM orders",
        True,
    ),
    # 17. Division by zero safety (literal zero error vs unguarded warning)
    VerifierCase(
        "bad_literal_division_by_zero",
        "division_safety",
        "Compute revenue ratio",
        "SELECT SUM(amount) / 0 AS bad_ratio FROM orders",
        False,
    ),
    VerifierCase(
        "ok_division_with_warning_not_blocked",
        "division_safety",
        "What is the discount share of order revenue?",
        "SELECT SUM(discount_amt) / SUM(amount) AS disc_share FROM orders",
        True,
    ),
]


def test_semantic_verifier_38_case_precision_recall_and_category_breakdown() -> None:
    """Evaluate TP, FP, TN, FN, Precision, Recall, F1, and per-category breakdown across 38 labelled cases."""
    assert len(_LABELLED_CASES) >= 38

    tp = fp = tn = fn = 0
    mismatches: list[str] = []
    by_category: dict[str, dict[str, int]] = {}

    for case in _LABELLED_CASES:
        res = verify_sql_semantics(
            question=case.question,
            sql=case.sql,
            dialect="sqlite",
            tables=_TABLES,
            relationships=_RELATIONSHIPS,
            semantic_layer=_SEMANTIC_LAYER if case.use_semantic_layer else None,
        )
        cat_bucket = by_category.setdefault(
            case.category, {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
        )
        predicted = res.verified
        if case.expected_verified and predicted:
            tp += 1
            cat_bucket["tp"] += 1
        elif not case.expected_verified and predicted:
            fp += 1
            cat_bucket["fp"] += 1
            mismatches.append(f"FP:{case.case_id} ({res.explanation})")
        elif not case.expected_verified and not predicted:
            tn += 1
            cat_bucket["tn"] += 1
        else:
            fn += 1
            cat_bucket["fn"] += 1
            mismatches.append(f"FN:{case.case_id} ({res.explanation})")

    precision = tp / (tp + fp) if (tp + fp) > 0 else None
    recall = tp / (tp + fn) if (tp + fn) > 0 else None
    f1 = (
        (2 * precision * recall / (precision + recall))
        if (precision is not None and recall is not None and (precision + recall) > 0)
        else None
    )
    defect_detection_recall = tn / (tn + fp) if (tn + fp) > 0 else None

    assert len(by_category) >= 15
    assert precision is not None and precision >= 0.90, f"Precision={precision}: {mismatches}"
    assert recall is not None and recall >= 0.90, f"Recall={recall}: {mismatches}"
    assert f1 is not None and f1 >= 0.90, f"F1={f1}: {mismatches}"
    assert defect_detection_recall is not None and defect_detection_recall >= 0.90, (
        f"Defect recall={defect_detection_recall}: {mismatches}"
    )
    assert fp == 0 and fn == 0, f"Unexpected semantic verifier mismatches: {mismatches}"
