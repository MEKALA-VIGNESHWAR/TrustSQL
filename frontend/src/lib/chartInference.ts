import type { AskAnswerData, CellValue } from "@/api/types";
import { formatCompactCurrency, formatCompactNumber, formatCurrency, formatNumber } from "@/lib/format";

export type ChartKind = "kpi" | "line" | "bar" | "table_only";

export interface InferredChart {
  kind: ChartKind;
  xKey?: string;
  measureKeys: string[];
  rows: Array<Record<string, CellValue>>;
  hasOtherBucket?: boolean;
  summary: string;
  reason?: string;
}

export function isCurrencyColumn(col: string): boolean {
  const lower = col.toLowerCase();
  return (
    lower.includes("revenue") ||
    lower.includes("amt") ||
    lower.includes("amount") ||
    lower.includes("sales") ||
    lower.includes("cost") ||
    lower.includes("price")
  );
}

export function formatMeasureValue(col: string, val: number, compact = false): string {
  if (isCurrencyColumn(col)) {
    return compact ? formatCompactCurrency(val) : formatCurrency(val);
  }
  const lower = col.toLowerCase();
  if (lower.includes("pct") || lower.includes("percent")) {
    return `${val > 0 ? "+" : ""}${val.toFixed(1)}%`;
  }
  return compact ? formatCompactNumber(val) : formatNumber(val);
}

function isDateLikeColumn(col: string, sampleVal: CellValue): boolean {
  const lower = col.toLowerCase();
  if (
    lower.includes("date") ||
    lower.includes("_dt") ||
    lower.includes("month") ||
    lower.includes("week") ||
    lower.includes("day") ||
    lower.includes("period") ||
    lower.includes("year")
  ) {
    return true;
  }
  if (typeof sampleVal === "string" && /^\d{4}-\d{2}(-\d{2})?/.test(sampleVal)) {
    return true;
  }
  return false;
}

/**
 * Selects chart representation strictly following TrustSQL chart rules:
 * - 1 value -> KPI card
 * - > 6 columns or text-heavy -> table only
 * - date + 1..4 measures -> line chart
 * - category <= 12 -> horizontal sorted bars
 * - category > 12 -> top 10 + Other + table link
 */
export function inferChartSpec(answer: AskAnswerData | null): InferredChart {
  if (!answer || answer.rows.length === 0 || answer.columns.length === 0) {
    return {
      kind: "table_only",
      measureKeys: [],
      rows: [],
      summary: "No rows returned to chart.",
      reason: "Empty result set.",
    };
  }

  const { columns, rows } = answer;

  if (rows.length === 1 && columns.length === 1 && typeof rows[0][columns[0]] === "number") {
    const col = columns[0];
    const val = rows[0][col] as number;
    return {
      kind: "kpi",
      measureKeys: [col],
      rows,
      summary: `${col.replace(/_/g, " ")} is ${formatMeasureValue(col, val)}.`,
    };
  }

  if (columns.length > 6) {
    return {
      kind: "table_only",
      measureKeys: [],
      rows,
      summary: `Table with ${columns.length} columns and ${rows.length} rows.`,
      reason: "More than 6 columns are shown as a table for clarity.",
    };
  }

  const numericCols = columns.filter((c) => typeof rows[0][c] === "number");
  const textCols = columns.filter((c) => typeof rows[0][c] === "string");

  if (numericCols.length === 0 || (textCols.length >= 3 && numericCols.length <= 1)) {
    return {
      kind: "table_only",
      measureKeys: [],
      rows,
      summary: `Text-focused table with ${rows.length} rows.`,
      reason: "Text-heavy results are best read in a table.",
    };
  }

  const xKey = textCols[0] ?? columns[0];
  const measureKeys = numericCols.slice(0, 4);

  if (isDateLikeColumn(xKey, rows[0][xKey]) && measureKeys.length >= 1) {
    const first = rows[0];
    const last = rows[rows.length - 1];
    return {
      kind: "line",
      xKey,
      measureKeys,
      rows,
      summary: `Line chart of ${measureKeys.join(", ")} across ${rows.length} periods from ${String(
        first[xKey]
      )} to ${String(last[xKey])}.`,
    };
  }

  const primaryMeasure = measureKeys[0];
  const sorted = [...rows].sort(
    (a, b) => Number(b[primaryMeasure] ?? 0) - Number(a[primaryMeasure] ?? 0)
  );

  if (sorted.length > 12) {
    const top10 = sorted.slice(0, 10);
    const rest = sorted.slice(10);
    const otherSum = rest.reduce(
      (acc, r) => acc + Number(r[primaryMeasure] ?? 0),
      0
    );
    const withOther = [
      ...top10,
      { [xKey]: "Other", [primaryMeasure]: otherSum },
    ];
    return {
      kind: "bar",
      xKey,
      measureKeys: [primaryMeasure],
      rows: withOther,
      hasOtherBucket: true,
      summary: `Horizontal bar chart showing top 10 ${xKey} plus Other by ${primaryMeasure}; ${String(
        top10[0][xKey]
      )} leads at ${formatMeasureValue(
        primaryMeasure,
        Number(top10[0][primaryMeasure] ?? 0)
      )}.`,
    };
  }

  return {
    kind: "bar",
    xKey,
    measureKeys: [primaryMeasure],
    rows: sorted,
    summary: `Horizontal bar chart of ${sorted.length} ${xKey} categories by ${primaryMeasure}; ${String(
      sorted[0][xKey]
    )} leads at ${formatMeasureValue(
      primaryMeasure,
      Number(sorted[0][primaryMeasure] ?? 0)
    )}.`,
  };
}
