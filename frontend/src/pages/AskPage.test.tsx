import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TrustChip } from "@/components/ask/TrustChip";
import { DetailsDrawerProvider } from "@/components/DetailsDrawer";
import { ToastProvider } from "@/components/Toast";
import { AskPage } from "@/pages/AskPage";

function renderAsk(hasConfirmedSource = true) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <MemoryRouter initialEntries={["/ask"]}>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
          <DetailsDrawerProvider>
            <AskPage hasConfirmedSource={hasConfirmedSource} />
          </DetailsDrawerProvider>
        </ToastProvider>
      </QueryClientProvider>
    </MemoryRouter>
  );
}

describe("TrustChip", () => {
  it("always renders icon, label, and percent for High, Medium, Low, and Abstained", () => {
    const { rerender } = render(
      <TrustChip confidence={{ score: 0.91, label: "high" }} status="answered" />
    );
    expect(screen.getByText("High 91%")).toBeInTheDocument();

    rerender(
      <TrustChip confidence={{ score: 0.64, label: "medium" }} status="answered" />
    );
    expect(
      screen.getByText("Medium 64% · Check before relying on it")
    ).toBeInTheDocument();

    rerender(
      <TrustChip confidence={{ score: 0.31, label: "low" }} status="answered" />
    );
    expect(screen.getByText("Low 31%")).toBeInTheDocument();

    rerender(<TrustChip confidence={null} status="abstained" />);
    expect(
      screen.getByText("Abstained · Not enough certainty to answer")
    ).toBeInTheDocument();
  });
});

describe("AskPage states and composer", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it("renders empty state and disables composer with visible reason when no confirmed source exists", () => {
    vi.stubEnv("VITE_USE_MOCKS", "true");
    renderAsk(false);

    expect(
      screen.getByRole("heading", { name: "Ask about your business", level: 1 })
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Connect and confirm a read-only data source/i)
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Business Question")).toBeDisabled();
  });

  it("runs StageStepper and renders KPI AnswerCard with TrustChip, steps, and DetailsDrawer", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "true");
    renderAsk(true);

    fireEvent.click(
      screen.getByRole("button", { name: "What was my revenue last month?" })
    );
    const input = screen.getByLabelText("Business Question");
    expect(input).toHaveValue("What was my revenue last month?");

    fireEvent.keyDown(input, { key: "Enter", shiftKey: false });
    expect(screen.getByText("Analyzing your question…")).toBeInTheDocument();

    await waitFor(
      () => {
        expect(screen.getAllByText("₹4,82,500").length).toBeGreaterThanOrEqual(1);
      },
      { timeout: 3000 }
    );
    expect(screen.getByText("High 92%")).toBeInTheDocument();
    expect(
      screen.getByText("Approved metric: Net revenue v3")
    ).toBeInTheDocument();
    expect(screen.getByText("How this was calculated")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Answer Details");
  });

  it("renders low-confidence banner, clarification flow, abstained, blocked, and error states", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "true");
    renderAsk(true);

    const submitText = (text: string) => {
      const input = screen.getByLabelText("Business Question");
      fireEvent.change(input, { target: { value: text } });
      fireEvent.click(screen.getByRole("button", { name: "Send question" }));
    };

    // 1. Low-confidence / Medium warning banner
    submitText("Which products have declining sales?");
    await waitFor(
      () => {
        expect(
          screen.getByText("Check this answer before using it")
        ).toBeInTheDocument();
      },
      { timeout: 3000 }
    );

    // 2. Clarification -> resume in place
    submitText("Compare this month with last month.");
    await waitFor(
      () => {
        expect(screen.getByText("Clarification needed")).toBeInTheDocument();
      },
      { timeout: 3000 }
    );
    fireEvent.click(screen.getByRole("button", { name: "Use my default" }));
    await waitFor(
      () => {
        expect(screen.getByText(/This month leads with/i)).toBeInTheDocument();
      },
      { timeout: 3000 }
    );

    // 3. Abstained
    submitText("What is the weather tomorrow?");
    await waitFor(
      () => {
        expect(
          screen.getByText("I can't answer this reliably yet")
        ).toBeInTheDocument();
      },
      { timeout: 3000 }
    );
    fireEvent.click(screen.getByRole("button", { name: "Show best attempt" }));
    expect(screen.getByText("Unverified best attempt")).toBeInTheDocument();

    // 4. Blocked
    submitText("DROP TABLE ord_hdr;");
    await waitFor(
      () => {
        expect(screen.getByText("Blocked for safety")).toBeInTheDocument();
      },
      { timeout: 3000 }
    );

    // 5. Error
    submitText("Trigger error state");
    await waitFor(
      () => {
        expect(
          screen.getByText("Could not complete this query")
        ).toBeInTheDocument();
      },
      { timeout: 3000 }
    );
    expect(
      screen.getByRole("button", { name: /Copy request ID/i })
    ).toBeInTheDocument();
  }, 15000);
});
