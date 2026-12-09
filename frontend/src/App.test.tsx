import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TrustSqlShell } from "@/App";
import { DetailsDrawerProvider, useDetailsDrawer } from "@/components/DetailsDrawer";
import { ToastProvider } from "@/components/Toast";

function renderShell(initialPath = "/ask") {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
          <TrustSqlShell />
        </ToastProvider>
      </QueryClientProvider>
    </MemoryRouter>
  );
}

function mockHealthyFetch() {
  return vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(
      JSON.stringify({
        status: "ok",
        service: "trustsql-backend",
        version: "0.1.0",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    )
  );
}

describe("TrustSQL U3 app shell and routing", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    document.documentElement.classList.remove("dark");
    if (typeof window.localStorage?.clear === "function") {
      window.localStorage.clear();
    }
  });

  it("renders loading state and then ok health status on /ask", async () => {
    mockHealthyFetch();

    renderShell("/ask");
    expect(screen.getByText("API: Checking...")).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText("API: ok")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("heading", { name: "Ask about your business", level: 1 })
    ).toBeInTheDocument();
  });

  it("renders structured error state when /api/health fails", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response("Service Unavailable", { status: 503 })
    );

    renderShell("/ask");

    await waitFor(() => {
      expect(screen.getByText("API: Offline")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Backend unavailable");
  });

  it("navigates routes via sidebar, populates suggested question, and toggles theme", async () => {
    mockHealthyFetch();

    renderShell("/ask");

    const chip = screen.getByRole("button", {
      name: "What was my revenue last month?",
    });
    fireEvent.click(chip);
    expect(screen.getByLabelText("Business Question")).toHaveValue(
      "What was my revenue last month?"
    );

    const overviewLinks = screen.getAllByRole("link", { name: "Overview" });
    fireEvent.click(overviewLinks[0]);
    await waitFor(() => {
      expect(
        screen.getByRole("heading", {
          name: "Workspace Overview",
          level: 1,
        })
      ).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Toggle color theme" }));
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("opens command palette with Ctrl+K and navigates to Data Sources", async () => {
    mockHealthyFetch();
    renderShell("/ask");

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const searchInput = await screen.findByLabelText("Search screens and actions");
    fireEvent.change(searchInput, { target: { value: "Data Sources" } });

    const option = screen.getByRole("button", { name: /Data Sources/i });
    fireEvent.click(option);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Data Sources", level: 1 })
      ).toBeInTheDocument();
    });
  });

  it("keeps Lab admin-only until enabled from user menu", async () => {
    mockHealthyFetch();
    renderShell("/ask");

    expect(screen.queryByRole("link", { name: "Lab" })).not.toBeInTheDocument();

    const userMenuBtn = screen.getByRole("button", { name: "User menu" });
    fireEvent.keyDown(userMenuBtn, { key: "Enter" });
    const adminItem = await screen.findByText("Enable Admin (Lab)");
    fireEvent.click(adminItem);

    const labLinks = screen.getAllByRole("link", { name: "Lab" });
    fireEvent.click(labLinks[0]);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Evaluation Dashboard", level: 1 })
      ).toBeInTheDocument();
    });
  });

  it("opens DetailsDrawer and closes with Esc", () => {
    function Probe() {
      const { openDetails } = useDetailsDrawer();
      return (
        <button
          type="button"
          onClick={() =>
            openDetails({
              title: "Query Details",
              description: "Inspect SQL and trust checks",
              content: <div>Drawer body content</div>,
            })
          }
        >
          Open Probe
        </button>
      );
    }

    render(
      <DetailsDrawerProvider>
        <Probe />
      </DetailsDrawerProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Probe" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Drawer body content");

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
