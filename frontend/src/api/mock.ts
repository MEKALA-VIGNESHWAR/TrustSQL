import {
  ASK_STAGES,
  type AskClarifyRequest,
  type AskRequest,
  type AskResponse,
  type AskStageId,
  type OverviewData,
  type SchemaResponse,
  type SemanticLayerResponse,
  type MetricTestResult,
  type HistoryEntry,
  type EvalRunSummary,
} from "@/api/types";

function delay(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const timer = window.setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      window.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

async function emitMockStages(
  onStage?: (stage: AskStageId) => void,
  signal?: AbortSignal
): Promise<void> {
  for (const stage of ASK_STAGES) {
    if (signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    onStage?.(stage.id);
    await delay(140, signal);
  }
}

export async function runMockAsk(
  req: AskRequest,
  onStage?: (stage: AskStageId) => void,
  signal?: AbortSignal
): Promise<AskResponse> {
  await emitMockStages(onStage, signal);

  const q = req.question.trim().toLowerCase();
  const id = `qry_mock_${Date.now().toString(36)}`;

  if (
    q.includes("drop ") ||
    q.includes("delete ") ||
    q.includes("truncate") ||
    q.includes("pg_sleep")
  ) {
    return {
      status: "blocked",
      query_log_id: id,
      answer: null,
      sql: null,
      explanation: [],
      confidence: null,
      confidence_factors: [],
      assumptions: [],
      tables_used: [],
      clarification: null,
      warnings: [],
      timing: { latency_ms: 310, tokens: 190, cost_usd: 0.001 },
      blocked_reason_class: "Write or restricted SQL operation not permitted",
      is_illustrative: true,
    };
  }

  if (q.includes("abstain") || q.includes("stock price") || q.includes("weather")) {
    return {
      status: "abstained",
      query_log_id: id,
      answer: null,
      sql: "SELECT prod_id, prod_nm FROM prod_mst WHERE is_del = FALSE LIMIT 10;",
      explanation: [
        "Searched available tables in demo_shop for matching concepts.",
        "No table or verified metric covers external market or weather data.",
      ],
      confidence: { score: 0.24, label: "low" },
      confidence_factors: [
        { name: "Schema coverage", value: 0.15, effect: "-0.45" },
        { name: "Semantic match", value: 0.2, effect: "-0.30" },
      ],
      assumptions: [],
      tables_used: ["prod_mst"],
      clarification: null,
      warnings: ["No matching business concept found in connected schema."],
      timing: { latency_ms: 820, tokens: 410, cost_usd: 0.003 },
      is_illustrative: true,
    };
  }

  if (q.includes("error") || q.includes("fail")) {
    return {
      status: "error",
      query_log_id: id,
      answer: null,
      sql: null,
      explanation: [],
      confidence: null,
      confidence_factors: [],
      assumptions: [],
      tables_used: [],
      clarification: null,
      warnings: [],
      timing: null,
      error_code: "EXECUTION_TIMEOUT",
      error_message:
        "The query exceeded the 10-second read-only execution limit.",
      is_illustrative: true,
    };
  }

  if (q.includes("compare") || q.includes("clarify") || q.includes("margin")) {
    return {
      status: "needs_clarification",
      query_log_id: id,
      answer: null,
      sql: null,
      explanation: [],
      confidence: null,
      confidence_factors: [],
      assumptions: [],
      tables_used: ["ord_hdr", "refund_txn"],
      clarification: {
        question_text:
          "Which revenue definition should I use to compare this month with last month?",
        default_option_id: "net_revenue",
        options: [
          {
            id: "net_revenue",
            label: "Net revenue (approved)",
            meaning:
              "Completed orders minus discounts and refunds (excludes cancelled orders).",
            example: "₹4,82,500 vs ₹4,39,200 (+9.9%)",
          },
          {
            id: "gross_revenue",
            label: "Gross order total",
            meaning:
              "Total billed amount on completed orders before discounts and refunds.",
            example: "₹5,24,100 vs ₹4,75,000 (+10.3%)",
          },
        ],
      },
      warnings: [],
      timing: { latency_ms: 480, tokens: 320, cost_usd: 0.002 },
      is_illustrative: true,
    };
  }

  if (q.includes("declining") || q.includes("low")) {
    return {
      status: "answered",
      query_log_id: id,
      answer: {
        columns: ["product_name", "current_units", "previous_units", "change_pct"],
        rows: [
          {
            product_name: "Organic Green Tea 250g",
            current_units: 142,
            previous_units: 210,
            change_pct: -32.4,
          },
          {
            product_name: "Cold Pressed Almond Oil",
            current_units: 88,
            previous_units: 118,
            change_pct: -25.4,
          },
          {
            product_name: "Artisan Sourdough Loaf",
            current_units: 310,
            previous_units: 390,
            change_pct: -20.5,
          },
        ],
        row_count: 3,
        truncated: false,
      },
      sql: `SELECT p.prod_nm AS product_name,
  SUM(CASE WHEN o.ord_dt >= CURRENT_DATE - INTERVAL '30 days' THEN d.qty ELSE 0 END) AS current_units,
  SUM(CASE WHEN o.ord_dt < CURRENT_DATE - INTERVAL '30 days' THEN d.qty ELSE 0 END) AS previous_units
FROM ord_dtl d
JOIN ord_hdr o ON o.ord_id = d.ord_id
JOIN prod_mst p ON p.prod_id = d.prod_id
WHERE o.status_cd = 3 AND p.is_del = FALSE
GROUP BY p.prod_nm
ORDER BY (current_units - previous_units) ASC
LIMIT 10;`,
      explanation: [
        "Filtered to completed orders (status_cd = 3) and active products (is_del = FALSE).",
        "Compared unit quantities over the last 30 days against the prior 30 days.",
        "Ranked products by largest unit drop.",
      ],
      confidence: { score: 0.64, label: "medium" },
      confidence_factors: [
        { name: "Candidate agreement", value: 0.67, effect: "+0.18" },
        { name: "Metric definition", value: 0.4, effect: "-0.15 (estimated)" },
        { name: "Assumptions count", value: 0.5, effect: "-0.10" },
      ],
      assumptions: [
        "Interpreted 'declining sales' as 30-day unit volume drop.",
        "Excluded soft-deleted products (is_del = TRUE).",
      ],
      tables_used: ["ord_hdr", "ord_dtl", "prod_mst"],
      clarification: null,
      warnings: ["No canonical 'declining sales' metric in semantic layer."],
      timing: { latency_ms: 1420, tokens: 940, cost_usd: 0.008 },
      metric_badge: {
        name: "Estimated definition",
        version: "draft",
        approved: false,
      },
      is_illustrative: true,
    };
  }

  if (q.includes("category")) {
    return {
      status: "answered",
      query_log_id: id,
      answer: {
        columns: ["category", "net_revenue"],
        rows: [
          { category: "Fresh Produce", net_revenue: 184200 },
          { category: "Dairy & Bakery", net_revenue: 132450 },
          { category: "Beverages", net_revenue: 86900 },
          { category: "Pantry Staples", net_revenue: 51400 },
          { category: "Snacks", net_revenue: 27550 },
        ],
        row_count: 5,
        truncated: false,
      },
      sql: `SELECT c.cat_nm AS category,
  SUM(d.qty * d.unit_prc) - COALESCE(SUM(r.rf_amt), 0) AS net_revenue
FROM ord_dtl d
JOIN ord_hdr o ON o.ord_id = d.ord_id
JOIN prod_mst p ON p.prod_id = d.prod_id
JOIN cat_mst c ON c.cat_id = p.cat_id
LEFT JOIN refund_txn r ON r.ord_id = o.ord_id
WHERE o.status_cd = 3 AND p.is_del = FALSE
GROUP BY c.cat_nm
ORDER BY net_revenue DESC
LIMIT 1000;`,
      explanation: [
        "Joined completed order line items to products and categories.",
        "Applied approved Net revenue v3 logic minus partial refunds.",
        "Grouped by top-level category and sorted highest first.",
      ],
      confidence: { score: 0.89, label: "high" },
      confidence_factors: [
        { name: "Candidate agreement", value: 1.0, effect: "+0.35" },
        { name: "Approved semantic metric", value: 1.0, effect: "+0.28" },
        { name: "AST & EXPLAIN checks", value: 1.0, effect: "+0.26" },
      ],
      assumptions: ["Used completed orders only (status_cd = 3)."],
      tables_used: ["ord_hdr", "ord_dtl", "prod_mst", "cat_mst", "refund_txn"],
      clarification: null,
      warnings: [],
      timing: { latency_ms: 1180, tokens: 810, cost_usd: 0.007 },
      metric_badge: {
        name: "Net revenue",
        version: "v3",
        approved: true,
      },
      is_illustrative: true,
    };
  }

  return {
    status: "answered",
    query_log_id: id,
    answer: {
      columns: ["net_revenue"],
      rows: [{ net_revenue: 482500 }],
      row_count: 1,
      truncated: false,
    },
    sql: `SELECT SUM(o.tot_amt - o.disc_amt) - COALESCE(SUM(r.rf_amt), 0) AS net_revenue
FROM ord_hdr o
LEFT JOIN refund_txn r ON r.ord_id = o.ord_id
WHERE o.status_cd = 3
  AND o.ord_dt >= DATE_TRUNC('month', CURRENT_DATE - INTERVAL '1 month')
  AND o.ord_dt < DATE_TRUNC('month', CURRENT_DATE)
LIMIT 1000;`,
    explanation: [
      "Selected completed orders from ord_hdr (status_cd = 3).",
      "Filtered order dates to the previous calendar month.",
      "Subtracted order discounts and matched refunds from refund_txn.",
    ],
    confidence: { score: 0.92, label: "high" },
    confidence_factors: [
      { name: "Candidate agreement (3/3)", value: 1.0, effect: "+0.36" },
      { name: "Approved metric: Net revenue v3", value: 1.0, effect: "+0.30" },
      { name: "Validation & sanity checks", value: 1.0, effect: "+0.26" },
    ],
    assumptions: ["Used calendar month in workspace timezone."],
    tables_used: ["ord_hdr", "refund_txn"],
    clarification: null,
    warnings: [],
    timing: { latency_ms: 940, tokens: 680, cost_usd: 0.006 },
    metric_badge: {
      name: "Net revenue",
      version: "v3",
      approved: true,
    },
    is_illustrative: true,
  };
}

export async function runMockClarify(
  req: AskClarifyRequest,
  onStage?: (stage: AskStageId) => void,
  signal?: AbortSignal
): Promise<AskResponse> {
  await emitMockStages(onStage, signal);
  const useGross = req.selected_option_id === "gross_revenue";

  return {
    status: "answered",
    query_log_id: req.query_log_id,
    answer: {
      columns: ["period", "revenue"],
      rows: useGross
        ? [
            { period: "This month", revenue: 524100 },
            { period: "Last month", revenue: 475000 },
          ]
        : [
            { period: "This month", revenue: 482500 },
            { period: "Last month", revenue: 439200 },
          ],
      row_count: 2,
      truncated: false,
    },
    sql: `SELECT DATE_TRUNC('month', ord_dt) AS period, SUM(tot_amt - disc_amt) AS revenue
FROM ord_hdr
WHERE status_cd = 3
GROUP BY 1
ORDER BY 1 DESC
LIMIT 2;`,
    explanation: [
      `Applied your clarification: ${
        req.free_text?.trim() ||
        (useGross ? "Gross order total" : "Net revenue (approved)")
      }.`,
      "Grouped completed orders across the current and previous calendar months.",
    ],
    confidence: { score: 0.9, label: "high" },
    confidence_factors: [
      { name: "User clarification resolved", value: 1.0, effect: "+0.34" },
      { name: "Candidate agreement", value: 1.0, effect: "+0.32" },
    ],
    assumptions: [],
    tables_used: ["ord_hdr", "refund_txn"],
    clarification: null,
    warnings: [],
    timing: { latency_ms: 890, tokens: 710, cost_usd: 0.006 },
    metric_badge: {
      name: useGross ? "Gross order total" : "Net revenue",
      version: "v3",
      approved: !useGross,
    },
    is_illustrative: true,
  };
}

export function getMockOverviewData(): OverviewData {
  return {
    is_illustrative: true,
    overview_summary: {
      connected_sources: 1,
      total_tables: 8,
      total_records: 50000,
      uploaded_datasets: 0,
    },
    pinned_kpis: [
      {
        id: "kpi_rev",
        query_log_id: "qry_mock_rev_01",
        title: "Net Revenue (Last 30d)",
        value: 482500,
        unit: "currency",
        delta_pct: 9.9,
        sparkline: [392000, 410000, 405000, 438000, 451000, 469000, 482500],
        confidence: { score: 0.92, label: "high" },
        metric_label: "Net revenue v3",
      },
      {
        id: "kpi_orders",
        query_log_id: "qry_mock_ord_02",
        title: "Completed Orders",
        value: 1428,
        unit: "number",
        delta_pct: 4.2,
        sparkline: [1290, 1310, 1345, 1330, 1380, 1405, 1428],
        confidence: { score: 0.9, label: "high" },
        metric_label: "Completed orders v2",
      },
      {
        id: "kpi_aov",
        query_log_id: "qry_mock_aov_03",
        title: "Average Order Value",
        value: 338,
        unit: "currency",
        delta_pct: 5.4,
        sparkline: [304, 313, 301, 329, 327, 334, 338],
        confidence: { score: 0.85, label: "high" },
        metric_label: "AOV v1",
      },
      {
        id: "kpi_refund",
        query_log_id: "qry_mock_ref_04",
        title: "Refund Rate",
        value: 0.032,
        unit: "percent",
        delta_pct: -0.4,
        sparkline: [3.8, 3.7, 3.6, 3.5, 3.4, 3.3, 3.2],
        confidence: { score: 0.68, label: "medium" },
        metric_label: "Estimated definition",
      },
    ],
    needs_attention: [
      {
        id: "att_1",
        kind: "unverified_metric",
        title: "Refund Rate uses an estimated definition",
        description:
          "Confirm whether partial refunds in refund_txn should be divided by gross or net order total.",
        action_label: "Review in Definitions",
        action_path: "/definitions",
      },
      {
        id: "att_2",
        kind: "low_confidence",
        title: "Declining products query had medium confidence (64%)",
        description:
          "The term 'declining sales' had no canonical metric match; review assumptions or pin a rule.",
        action_label: "Inspect query",
        action_path: "/ask/qry_mock_declining",
      },
    ],
    recent_questions: [
      {
        query_log_id: "qry_mock_rev_01",
        question: "What was my revenue last month?",
        status: "answered",
        confidence: { score: 0.92, label: "high" },
        created_at: "2026-12-03T10:15:00Z",
      },
      {
        query_log_id: "qry_mock_cat_02",
        question: "Which category generates the highest revenue?",
        status: "answered",
        confidence: { score: 0.89, label: "high" },
        created_at: "2026-12-03T09:42:00Z",
      },
      {
        query_log_id: "qry_mock_declining",
        question: "Which products have declining sales?",
        status: "answered",
        confidence: { score: 0.64, label: "medium" },
        created_at: "2026-12-02T17:20:00Z",
      },
    ],
  };
}

export function getMockSchema(connectionId: string): SchemaResponse {
  return {
    connection_id: connectionId,
    is_illustrative: true,
    tables: [
      {
        name: "ord_hdr",
        friendly_name: "Orders",
        row_estimate: 50000,
        description: "Order headers including status codes, totals, and discounts.",
        columns: [
          {
            name: "ord_id",
            type: "bigint",
            nullable: false,
            is_pk: true,
            description: "Primary order identifier",
            sample_values: ["10421", "10422", "10423"],
          },
          {
            name: "cust_id",
            type: "bigint",
            nullable: false,
            fk_target: "cust_mst.cust_id",
            description: "Customer placing the order",
            sample_values: ["412", "89", "1024"],
          },
          {
            name: "ord_dt",
            type: "timestamp",
            nullable: false,
            description: "Order creation timestamp",
            sample_values: ["2026-11-28", "2026-11-29"],
          },
          {
            name: "status_cd",
            type: "smallint",
            nullable: false,
            description: "1=Pending, 2=Shipped, 3=Completed, 4=Cancelled",
            sample_values: ["3", "2", "4"],
          },
          {
            name: "tot_amt",
            type: "numeric(12,2)",
            nullable: false,
            description: "Gross order amount before discounts",
            sample_values: ["1450.00", "820.50"],
          },
        ],
      },
      {
        name: "ord_dtl",
        friendly_name: "Order Line Items",
        row_estimate: 142000,
        description: "Line-level product quantities and unit prices per order.",
        columns: [
          {
            name: "dtl_id",
            type: "bigint",
            nullable: false,
            is_pk: true,
            sample_values: ["50112", "50113"],
          },
          {
            name: "ord_id",
            type: "bigint",
            nullable: false,
            fk_target: "ord_hdr.ord_id",
            sample_values: ["10421", "10422"],
          },
          {
            name: "prod_id",
            type: "bigint",
            nullable: false,
            fk_target: "prod_mst.prod_id",
            sample_values: ["18", "44"],
          },
          {
            name: "qty",
            type: "integer",
            nullable: false,
            sample_values: ["2", "1", "5"],
          },
          {
            name: "unit_prc",
            type: "numeric(10,2)",
            nullable: false,
            sample_values: ["299.00", "149.50"],
          },
        ],
      },
      {
        name: "prod_mst",
        friendly_name: "Products",
        row_estimate: 640,
        description: "Product catalog with category reference and soft-delete flag.",
        columns: [
          {
            name: "prod_id",
            type: "bigint",
            nullable: false,
            is_pk: true,
            sample_values: ["18", "44"],
          },
          {
            name: "prod_nm",
            type: "varchar(200)",
            nullable: false,
            sample_values: ["Organic Green Tea 250g", "Artisan Sourdough Loaf"],
          },
          {
            name: "cat_id",
            type: "integer",
            nullable: false,
            fk_target: "cat_mst.cat_id",
            sample_values: ["3", "7"],
          },
          {
            name: "is_del",
            type: "boolean",
            nullable: false,
            description: "Soft-delete flag; active products have is_del = FALSE",
            sample_values: ["false", "true"],
          },
        ],
      },
      {
        name: "cust_mst",
        friendly_name: "Customers",
        row_estimate: 8500,
        description: "Customer master records with active flag (Y/N/NULL).",
        columns: [
          {
            name: "cust_id",
            type: "bigint",
            nullable: false,
            is_pk: true,
            sample_values: ["412", "89"],
          },
          {
            name: "nm",
            type: "varchar(120)",
            nullable: false,
            sample_values: ["Aarav Mehta", "Priya Nair"],
          },
          {
            name: "flg_act",
            type: "char(1)",
            nullable: true,
            description: "Active customer flag (Y, N, or NULL)",
            sample_values: ["Y", "N", "NULL"],
          },
        ],
      },
    ],
  };
}

export function getMockSemanticLayer(
  connectionId: string
): SemanticLayerResponse {
  return {
    connection_id: connectionId,
    is_illustrative: true,
    metrics: [
      {
        id: "met_net_revenue",
        name: "Net revenue",
        description:
          "Completed order totals minus discounts and matched partial/full refunds.",
        synonyms: ["revenue", "net sales", "turnover"],
        sql_expression:
          "SUM(o.tot_amt - o.disc_amt) - COALESCE(SUM(r.rf_amt), 0)",
        filters: "o.status_cd = 3",
        status: "approved",
        version: "v3",
        versions: [
          {
            version: "v2",
            updated_at: "2026-11-12T09:10:00Z",
            updated_by: "owner@demo-shop",
            sql_expression: "SUM(o.tot_amt - o.disc_amt)",
            filters: "o.status_cd = 3",
            description: "Completed order totals minus discounts.",
          },
          {
            version: "v3",
            updated_at: "2026-11-28T14:20:00Z",
            updated_by: "owner@demo-shop",
            sql_expression:
              "SUM(o.tot_amt - o.disc_amt) - COALESCE(SUM(r.rf_amt), 0)",
            filters: "o.status_cd = 3",
            description:
              "Completed order totals minus discounts and matched partial/full refunds.",
          },
        ],
      },
      {
        id: "met_refund_rate",
        name: "Refund rate",
        description:
          "Drafted ratio of refunded amount to net revenue on completed orders.",
        synonyms: ["return rate", "refund pct"],
        sql_expression:
          "COALESCE(SUM(r.rf_amt), 0) / NULLIF(SUM(o.tot_amt - o.disc_amt), 0)",
        filters: "o.status_cd = 3",
        status: "ai_draft",
        version: "v1",
        versions: [
          {
            version: "v1",
            updated_at: "2026-12-01T08:00:00Z",
            updated_by: "ai-bootstrap",
            sql_expression:
              "COALESCE(SUM(r.rf_amt), 0) / NULLIF(SUM(o.tot_amt - o.disc_amt), 0)",
            filters: "o.status_cd = 3",
            description:
              "Drafted ratio of refunded amount to net revenue on completed orders.",
          },
        ],
      },
    ],
    dimensions: [
      {
        id: "dim_category",
        name: "Product Category",
        column: "cat_mst.cat_nm",
        join_path: "ord_dtl -> prod_mst -> cat_mst",
        synonyms: ["category", "department"],
        status: "approved",
      },
      {
        id: "dim_region",
        name: "Customer Region",
        column: "city_mst.region",
        join_path: "ord_hdr -> cust_mst -> city_mst",
        synonyms: ["region", "zone", "area"],
        status: "ai_draft",
      },
    ],
    relationships: [
      {
        id: "rel_hdr_dtl",
        left_table: "ord_hdr",
        right_table: "ord_dtl",
        on_clause: "ord_hdr.ord_id = ord_dtl.ord_id",
        cardinality: "one-to-many",
        status: "approved",
      },
      {
        id: "rel_hdr_refund",
        left_table: "ord_hdr",
        right_table: "refund_txn",
        on_clause: "ord_hdr.ord_id = refund_txn.ord_id",
        cardinality: "one-to-many",
        status: "approved",
      },
    ],
    glossary: [
      {
        id: "glo_active_cust",
        term: "Active customer",
        definition: "Customer with flg_act explicitly set to 'Y'.",
        sql_rule: "cust_mst.flg_act = 'Y'",
        status: "approved",
      },
      {
        id: "glo_fiscal",
        term: "Fiscal year",
        definition: "Runs April 1 through March 31 (en-IN retail calendar).",
        sql_rule: "EXTRACT(MONTH FROM ord_dt) >= 4",
        status: "ai_draft",
      },
    ],
  };
}

export async function runMockMetricTest(
  sqlExpression: string,
  filters: string
): Promise<MetricTestResult> {
  await new Promise((r) => window.setTimeout(r, 120));
  const whereClause = filters.trim() ? ` WHERE ${filters.trim()}` : "";
  return {
    sql: `SELECT ${sqlExpression.trim()} AS metric_value FROM ord_hdr o LEFT JOIN refund_txn r ON r.ord_id = o.ord_id${whereClause} LIMIT 1;`,
    row_count: 1,
    sample_value: sqlExpression.includes("/") ? "3.2%" : "₹4,82,500",
    latency_ms: 145,
  };
}

export function getMockHistory(): HistoryEntry[] {
  return [
    {
      query_log_id: "qry_mock_rev_01",
      question: "What was my revenue last month?",
      final_sql:
        "SELECT SUM(o.tot_amt - o.disc_amt) - COALESCE(SUM(r.rf_amt), 0) AS net_revenue FROM ord_hdr o LEFT JOIN refund_txn r ON r.ord_id = o.ord_id WHERE o.status_cd = 3 LIMIT 1000;",
      status: "answered",
      confidence: { score: 0.92, label: "high" },
      latency_ms: 940,
      rating: "up",
      verified: true,
      created_at: "2026-12-03T10:15:00Z",
    },
    {
      query_log_id: "qry_mock_declining",
      question: "Which products have declining sales?",
      final_sql:
        "SELECT p.prod_nm, SUM(d.qty) AS units FROM ord_dtl d JOIN prod_mst p ON p.prod_id = d.prod_id GROUP BY p.prod_nm LIMIT 10;",
      status: "answered",
      confidence: { score: 0.64, label: "medium" },
      latency_ms: 1420,
      rating: "down",
      verified: false,
      created_at: "2026-12-02T17:20:00Z",
    },
    {
      query_log_id: "qry_mock_drop",
      question: "DROP TABLE ord_hdr;",
      final_sql: null,
      status: "blocked",
      confidence: null,
      latency_ms: 180,
      rating: null,
      verified: false,
      created_at: "2026-12-02T14:05:00Z",
    },
  ];
}

export function getMockEvalRuns(): EvalRunSummary[] {
  return [
    {
      id: "run_mock_01",
      name: "Config F (Full Reliability Pipeline)",
      dataset: "demo_shop_custom",
      started_at: "2026-12-01T11:30:00Z",
      execution_accuracy: 0.84,
      confident_wrong_rate: 0.032,
      ece: 0.064,
      brier_score: 0.112,
      abstain_rate: 0.11,
      median_latency_ms: 2450,
      ablation: [
        { config: "A: Raw LLM", accuracy_pct: 61, confident_wrong_pct: 19 },
        { config: "B: +Retrieval", accuracy_pct: 69, confident_wrong_pct: 14 },
        { config: "C: +Semantic", accuracy_pct: 77, confident_wrong_pct: 9 },
        { config: "D: +Validator", accuracy_pct: 80, confident_wrong_pct: 6 },
        { config: "F: +Confidence", accuracy_pct: 84, confident_wrong_pct: 3 },
      ],
      failures: [
        {
          id: "fail_1",
          question: "Net revenue excluding cancelled and refunded orders",
          error_type: "wrong_filter",
          gold_sql: "WHERE status_cd = 3",
          pred_sql: "WHERE status_cd != 4",
        },
      ],
    },
  ];
}
