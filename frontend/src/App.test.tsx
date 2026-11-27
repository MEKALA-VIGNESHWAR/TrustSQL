import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TrustSqlShell } from "@/App";

function renderShell() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <TrustSqlShell />
    </QueryClientProvider>
  );
}

describe("TrustSQL Phase 0 shell", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders loading state and then ok health status", async () => {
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

    renderShell();
    expect(screen.getByText("API: Checking...")).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText("API: ok")).toBeInTheDocument();
    });
    expect(screen.getByText(/trustsql-backend/)).toBeInTheDocument();
  });

  it("renders structured error state when /api/health fails", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response("Service Unavailable", { status: 503 })
    );

    renderShell();

    await waitFor(() => {
      expect(screen.getByText("API: Offline")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Backend unavailable"
    );
  });
});
