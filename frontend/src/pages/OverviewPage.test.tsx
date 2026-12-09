import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OverviewPage } from "@/pages/OverviewPage";

function renderOverview() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <QueryClientProvider client={queryClient}>
        <OverviewPage />
      </QueryClientProvider>
    </MemoryRouter>
  );
}

describe("OverviewPage", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it("renders honest empty states when mocks are off", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: "ok",
          service: "trustsql-backend",
          version: "0.1.0",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    renderOverview();

    expect(
      screen.getByRole("heading", { name: "Workspace Overview", level: 1 })
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText("No pinned metrics yet")).toBeInTheDocument();
    });
    expect(screen.getByText("No recent questions yet")).toBeInTheDocument();
    expect(screen.queryByText("Illustrative data")).not.toBeInTheDocument();
  });

  it("renders pinned KPI cards, sparklines, Needs attention, and recent questions in mock mode", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "true");
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: "ok",
          service: "trustsql-backend",
          version: "0.1.0",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    renderOverview();

    await waitFor(() => {
      expect(screen.getByText("₹4,82,500")).toBeInTheDocument();
    });
    expect(screen.getByText("Illustrative data")).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: "Net Revenue (Last 30d) 7-period trend" })
    ).toBeInTheDocument();
    expect(
      screen.getByText("Refund Rate uses an estimated definition")
    ).toBeInTheDocument();
    expect(
      screen.getByText("What was my revenue last month?")
    ).toBeInTheDocument();
  });
});
