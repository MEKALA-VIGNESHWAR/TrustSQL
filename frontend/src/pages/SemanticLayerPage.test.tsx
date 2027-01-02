import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "@/components/Toast";
import { SemanticLayerPage } from "@/pages/SemanticLayerPage";

function renderSemantic() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <MemoryRouter initialEntries={["/definitions"]}>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
          <SemanticLayerPage />
        </ToastProvider>
      </QueryClientProvider>
    </MemoryRouter>
  );
}

describe("U8 Business Definitions (SemanticLayerPage)", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it("renders honest empty state when mocks are off and endpoint is inactive", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response("Not Found", { status: 404 })
    );
    renderSemantic();

    await waitFor(() => {
      expect(screen.getByText("No metrics defined yet")).toBeInTheDocument();
    });
  });

  it("supports tabs, live metric test, approve & save, and version diff in mock mode", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "true");
    renderSemantic();

    await waitFor(() => {
      expect(screen.getByText("Illustrative data")).toBeInTheDocument();
    });
    expect(await screen.findByDisplayValue("Net revenue")).toBeInTheDocument();

    // Live test metric
    fireEvent.click(screen.getByRole("button", { name: "Test metric" }));
    await waitFor(() => {
      expect(screen.getByText("₹4,82,500")).toBeInTheDocument();
    });

    // Version diff
    fireEvent.click(screen.getByRole("button", { name: /Version diff/i }));
    expect(screen.getByText("Version History Diff")).toBeInTheDocument();

    // Approve & Save increments version
    fireEvent.click(screen.getByRole("button", { name: /Approve & Save/i }));
    expect(await screen.findByText("Approved v4")).toBeInTheDocument();

    // Switch tabs
    const dimTab = screen.getByRole("tab", { name: "Dimensions" });
    fireEvent.mouseDown(dimTab);
    fireEvent.click(dimTab);
    await waitFor(() => {
      expect(screen.getByText("Product Category")).toBeInTheDocument();
    });

    const relTab = screen.getByRole("tab", { name: "Relationships" });
    fireEvent.mouseDown(relTab);
    fireEvent.click(relTab);
    await waitFor(() => {
      expect(screen.getByText(/ord_hdr → ord_dtl/i)).toBeInTheDocument();
    });

    const gloTab = screen.getByRole("tab", { name: "Glossary" });
    fireEvent.mouseDown(gloTab);
    fireEvent.click(gloTab);
    await waitFor(() => {
      expect(screen.getByText("Active customer")).toBeInTheDocument();
    });
  });
});
