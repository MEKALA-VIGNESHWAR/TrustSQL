import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "@/components/Toast";
import { EvaluationPage } from "@/pages/EvaluationPage";
import { QueryHistoryPage } from "@/pages/QueryHistoryPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { TrustCenterPage } from "@/pages/TrustCenterPage";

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

describe("U9 History, Trust Center, Lab, and Settings", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it("filters QueryHistoryPage by Thumbs down and toggles verified example in mock mode", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "true");
    wrap(<QueryHistoryPage mode="history" />);

    await waitFor(() => {
      expect(
        screen.getByText("What was my revenue last month?")
      ).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Thumbs down" }));
    expect(
      screen.queryByText("What was my revenue last month?")
    ).not.toBeInTheDocument();
    expect(
      screen.getByText("Which products have declining sales?")
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Mark as verified example" })
    );
    expect(
      screen.getByRole("button", { name: "Verified example" })
    ).toBeInTheDocument();
  });

  it("renders TrustCenterPage 9-step validator and privacy toggle", async () => {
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

    wrap(<TrustCenterPage />);
    expect(
      screen.getByText("9-Step SQL Validation Pipeline")
    ).toBeInTheDocument();

    const privacySwitch = screen.getByRole("switch", {
      name: "Send small sample values to LLM",
    });
    expect(privacySwitch).toHaveAttribute("aria-checked", "true");
    fireEvent.click(privacySwitch);
    expect(privacySwitch).toHaveAttribute("aria-checked", "false");
  });

  it("renders EvaluationPage metrics and Start run in mock mode, and SettingsPage controls", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "true");
    wrap(<EvaluationPage />);

    await waitFor(() => {
      expect(screen.getByText("84%")).toBeInTheDocument();
    });
    expect(screen.getByText("0.064")).toBeInTheDocument();
    expect(screen.getByText("wrong_filter")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Start run" }));

    cleanup();
    const onSelect = vi.fn();
    wrap(
      <SettingsPage
        dark={false}
        themeMode="system"
        onSelectThemeMode={onSelect}
        onToggleTheme={() => undefined}
      />
    );
    expect(screen.getByText("en-IN · INR (₹)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Dark" }));
    expect(onSelect).toHaveBeenCalledWith("dark");
  });
});
