import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "@/components/Toast";
import { DataExplorerPage } from "@/pages/DataExplorerPage";
import { DatasetDetailsPage } from "@/pages/DatasetDetailsPage";
import { DataSourcesPage } from "@/pages/DataSourcesPage";

function wrap(ui: React.ReactNode) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>{ui}</ToastProvider>
      </QueryClientProvider>
    </MemoryRouter>
  );
}

describe("U7 DataSourcesPage & DataExplorerPage", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it("renders onboarding steps 1-4, validates PostgreSQL form, and validates file upload", async () => {
    wrap(<DataSourcesPage />);

    expect(
      screen.getByRole("list", { name: "Data source onboarding steps" })
    ).toHaveTextContent("1Connect source");
    expect(screen.getByText("Start asking")).toBeInTheDocument();

    // Form validation
    fireEvent.click(screen.getByRole("button", { name: /Test & Connect/i }));
    expect(
      screen.getByText("Please enter host, database name, and username.")
    ).toBeInTheDocument();

    // Switch to file upload tab
    const filesTab = screen.getByRole("tab", { name: "Upload CSV / Excel" });
    fireEvent.mouseDown(filesTab);
    fireEvent.click(filesTab);

    const fileInput = await screen.findByLabelText(
      /Drop a CSV or Excel file here/i
    );

    const badFile = new File(["hello"], "malware.exe", {
      type: "application/octet-stream",
    });
    fireEvent.change(fileInput, { target: { files: [badFile] } });
    expect(screen.getByRole("alert")).toHaveTextContent("Unsupported file type");

    const goodFile = new File(["a,b\n1,2\n"], "sales.csv", { type: "text/csv" });
    fireEvent.change(fileInput, { target: { files: [goodFile] } });
    expect(screen.getByText("sales.csv")).toBeInTheDocument();

    // ZIP bundle upload + relationship confirmation in mock mode
    vi.stubEnv("VITE_USE_MOCKS", "true");
    const zipFile = new File(["PK\x03\x04"], "shop_bundle.zip", {
      type: "application/zip",
    });
    fireEvent.change(fileInput, { target: { files: [zipFile] } });
    expect(screen.getByText("shop_bundle.zip")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Extract & Analyze ZIP/i }));

    await waitFor(() => {
      expect(screen.getByText("Extracted Tables (2)")).toBeInTheDocument();
    });
    expect(screen.getByText(/orders\.cust_id → customers\.cust_id/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Confirm Relationships/i }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Start Asking/i })).toBeInTheDocument();
    });
  });

  it("renders mock schema in DataExplorerPage, filters tables, and edits descriptions", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "true");
    wrap(<DataExplorerPage />);

    await waitFor(() => {
      expect(screen.getAllByText("ord_hdr").length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getByText("Illustrative data")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Filter tables"), {
      target: { value: "prod" },
    });
    expect(screen.getAllByText("prod_mst").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText("ord_hdr")).not.toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Edit table description" })
    );
    const descInput = screen.getByLabelText("Table description");
    fireEvent.change(descInput, { target: { value: "Active retail SKUs" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Active retail SKUs")).toBeInTheDocument();
  });

  it("renders DatasetDetailsPage analytics, correlation heatmap, and preview from backend API", async () => {
    if (typeof globalThis.ResizeObserver === "undefined") {
      globalThis.ResizeObserver = class ResizeObserver {
        observe() {}
        unobserve() {}
        disconnect() {}
      };
    }
    const mockFetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/workspaces/ws_1/datasets/ds_1")) {
        return new Response(
          JSON.stringify({
            dataset: {
              id: "ds_1",
              workspace_id: "ws_1",
              original_filename: "sales_metrics.csv",
              file_type: "csv",
              table_name: "",
              source_id: null,
              status: "analyzed",
              file_size_bytes: 2048,
              row_count: 10,
              created_at: "2026-12-17T00:00:00Z",
            },
            analytics: {
              file_name: "sales_metrics.csv",
              file_size_bytes: 2048,
              row_count: 10,
              column_count: 3,
              duplicate_rows: 1,
              total_null_cells: 2,
              chunked_streaming: false,
              columns: [
                {
                  name: "region",
                  original_name: "region",
                  data_type: "string",
                  null_count: 1,
                  null_pct: 10,
                  unique_count: 3,
                  unique_pct: 33.3,
                },
                {
                  name: "amount",
                  original_name: "amount",
                  data_type: "float64",
                  null_count: 0,
                  null_pct: 0,
                  unique_count: 9,
                  unique_pct: 90,
                },
              ],
              numeric_stats: [
                {
                  column: "amount",
                  count: 10,
                  min: 10,
                  max: 500,
                  mean: 110,
                  median: 45,
                  std: 140,
                  q1: 20,
                  q3: 100,
                  outlier_count: 1,
                  histogram: [{ label: "10–500", low: 10, high: 500, count: 10 }],
                },
              ],
              categorical_stats: [
                {
                  column: "region",
                  unique_count: 3,
                  top_values: [{ value: "North", count: 5, pct: 50 }],
                },
              ],
              correlation: {
                columns: ["amount", "qty"],
                matrix: [
                  [1.0, 0.95],
                  [0.95, 1.0],
                ],
              },
              computed_at: "2026-12-17T00:00:00Z",
            },
            preview: {
              dataset_id: "ds_1",
              columns: ["region", "amount"],
              rows: [{ region: "North", amount: 100 }],
              total_rows: 10,
              page: 1,
              page_size: 25,
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/api/workspaces")) {
        return new Response(JSON.stringify([{ id: "ws_1" }]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", { status: 404 });
    });

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const { Route, Routes } = await import("react-router-dom");
    render(
      <MemoryRouter initialEntries={["/datasets/ds_1"]}>
        <QueryClientProvider client={queryClient}>
          <ToastProvider>
            <Routes>
              <Route path="/datasets/:datasetId" element={<DatasetDetailsPage />} />
            </Routes>
          </ToastProvider>
        </QueryClientProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("sales_metrics.csv")).toBeInTheDocument();
    });
    expect(screen.getByText("2.0 KB")).toBeInTheDocument();
    expect(screen.getByText("Correlation Heatmap (Pearson)")).toBeInTheDocument();
    expect(screen.getAllByText("0.95")).toHaveLength(2);
    expect(screen.getByText("Data Preview")).toBeInTheDocument();
    mockFetch.mockRestore();
  });
});
