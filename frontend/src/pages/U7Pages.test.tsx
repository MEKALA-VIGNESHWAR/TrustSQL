import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "@/components/Toast";
import { DataExplorerPage } from "@/pages/DataExplorerPage";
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
    expect(screen.getByText("Active retail SKUs")).toBeInTheDocument();
  });
});
