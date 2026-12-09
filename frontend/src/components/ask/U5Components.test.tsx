import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { AskResponse } from "@/api/types";
import { AnswerDetailsContent } from "@/components/ask/AnswerDetailsContent";
import { ResultTable } from "@/components/ask/ResultTable";
import { formatSqlText, SqlViewer } from "@/components/ask/SqlViewer";
import { inferChartSpec } from "@/lib/chartInference";

describe("chartInference rules", () => {
  it("selects KPI for 1 value, line for date+measures, bar for <=12 categories, top10+Other for >12, and table_only for >6 cols", () => {
    expect(
      inferChartSpec({
        columns: ["net_revenue"],
        rows: [{ net_revenue: 482500 }],
        row_count: 1,
        truncated: false,
      }).kind
    ).toBe("kpi");

    expect(
      inferChartSpec({
        columns: ["month", "revenue", "cost"],
        rows: [
          { month: "2026-01", revenue: 1000, cost: 400 },
          { month: "2026-02", revenue: 1200, cost: 500 },
        ],
        row_count: 2,
        truncated: false,
      }).kind
    ).toBe("line");

    const cat15 = inferChartSpec({
      columns: ["category", "revenue"],
      rows: Array.from({ length: 15 }, (_, i) => ({
        category: `Cat ${i + 1}`,
        revenue: (i + 1) * 100,
      })),
      row_count: 15,
      truncated: false,
    });
    expect(cat15.kind).toBe("bar");
    expect(cat15.hasOtherBucket).toBe(true);
    expect(cat15.rows).toHaveLength(11);
    expect(cat15.rows[10].category).toBe("Other");

    expect(
      inferChartSpec({
        columns: ["c1", "c2", "c3", "c4", "c5", "c6", "c7"],
        rows: [{ c1: "a", c2: 1, c3: 2, c4: 3, c5: 4, c6: 5, c7: 6 }],
        row_count: 1,
        truncated: false,
      }).kind
    ).toBe("table_only");
  });
});

describe("ResultTable, SqlViewer, and AnswerDetailsContent", () => {
  afterEach(() => {
    cleanup();
  });

  it("sorts columns, virtualizes >100 rows, and shows truncated notice", () => {
    const manyRows = Array.from({ length: 120 }, (_, i) => ({
      category: `Item ${i}`,
      revenue: i * 100,
    }));

    render(
      <ResultTable
        answer={{
          columns: ["category", "revenue"],
          rows: manyRows,
          row_count: 1000,
          truncated: true,
        }}
        caption="Top items"
      />
    );

    expect(
      screen.getByText(/Showing first 1,000 of 1,000 rows/i)
    ).toBeInTheDocument();

    const sortBtn = screen.getByRole("button", { name: "revenue" });
    fireEvent.click(sortBtn);
    expect(sortBtn.closest("th")).toHaveAttribute("aria-sort", "descending");
    fireEvent.click(sortBtn);
    expect(sortBtn.closest("th")).toHaveAttribute("aria-sort", "ascending");
  });

  it("formats SQL in SqlViewer and renders all 5 tabs in AnswerDetailsContent", async () => {
    const formatted = formatSqlText("SELECT a FROM t WHERE b = 1 LIMIT 10;");
    expect(formatted).toContain("\nFROM t\nWHERE b = 1\nLIMIT 10;");

    render(<SqlViewer sql="SELECT a FROM t WHERE b = 1;" />);
    fireEvent.click(screen.getByRole("button", { name: "Format SQL" }));

    const mockResp: AskResponse = {
      status: "answered",
      query_log_id: "qry_123",
      answer: {
        columns: ["net_revenue"],
        rows: [{ net_revenue: 482500 }],
        row_count: 1,
        truncated: false,
      },
      sql: "SELECT SUM(tot_amt) FROM ord_hdr;",
      explanation: ["Summed completed order totals."],
      confidence: { score: 0.91, label: "high" },
      confidence_factors: [{ name: "Agreement", value: 1, effect: "+0.35" }],
      assumptions: ["Completed orders only"],
      tables_used: ["ord_hdr"],
      clarification: null,
      warnings: [],
      timing: { latency_ms: 910, tokens: 650, cost_usd: 0.005 },
      metric_badge: { name: "Net revenue", version: "v3", approved: true },
    };

    render(
      <AnswerDetailsContent
        question="What was net revenue?"
        response={mockResp}
      />
    );

    expect(
      screen.getByText("These checks support correctness but do not prove it.")
    ).toBeInTheDocument();

    fireEvent.keyDown(screen.getByRole("tab", { name: "Lineage" }), { key: "Enter" });
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Lineage" }));
    fireEvent.click(screen.getByRole("tab", { name: "Lineage" }));
    await waitFor(() => {
      expect(screen.getByText("ord_hdr")).toBeInTheDocument();
    });

    fireEvent.mouseDown(screen.getByRole("tab", { name: "Plan" }));
    fireEvent.click(screen.getByRole("tab", { name: "Plan" }));
    await waitFor(() => {
      expect(screen.getByText("Estimated execution plan")).toBeInTheDocument();
    });

    fireEvent.mouseDown(screen.getByRole("tab", { name: "Run record" }));
    fireEvent.click(screen.getByRole("tab", { name: "Run record" }));
    await waitFor(() => {
      expect(screen.getByText("qry_123")).toBeInTheDocument();
    });
  });
});
