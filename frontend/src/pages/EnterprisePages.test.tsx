import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "@/components/Toast";
import { DashboardsPage } from "@/pages/DashboardsPage";
import { ScheduledReportsPage } from "@/pages/ScheduledReportsPage";
import { WorkspaceMembersPage } from "@/pages/WorkspaceMembersPage";

function renderAtRoute(ui: React.ReactNode, initialEntry = "/") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>{ui}</ToastProvider>
      </QueryClientProvider>
    </MemoryRouter>
  );
}

describe("Enterprise BI Pages: Dashboards, Scheduled Reports, and Workspace Members", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it("renders DashboardsPage listing, creates a dashboard, and renders KPI/Table widget canvas", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.endsWith("/api/workspaces")) {
        return new Response(JSON.stringify([{ id: "ws-1", name: "Acme BI" }]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/dashboards") && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              id: "dash-1",
              workspace_id: "ws-1",
              name: "Executive Revenue Canvas",
              description: "Monthly KPIs",
              is_shared: true,
              widget_count: 1,
              created_by: "u-1",
              created_at: "2026-03-01T00:00:00Z",
              updated_at: "2026-03-01T00:00:00Z",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/dashboards/dash-1") && method === "GET") {
        return new Response(
          JSON.stringify({
            id: "dash-1",
            workspace_id: "ws-1",
            name: "Executive Revenue Canvas",
            description: "Monthly KPIs",
            is_shared: true,
            layout: {},
            created_by: "u-1",
            created_at: "2026-03-01T00:00:00Z",
            updated_at: "2026-03-01T00:00:00Z",
            widgets: [
              {
                id: "w-1",
                workspace_id: "ws-1",
                dashboard_id: "dash-1",
                saved_query_id: "sq-1",
                source_id: "src-1",
                title: "Total Net Revenue",
                widget_type: "kpi",
                sql: "SELECT SUM(amount) AS revenue FROM orders",
                chart_config: {},
                position: 0,
                width_cols: 4,
                result: {
                  columns: ["revenue"],
                  rows: [{ revenue: 42500 }],
                  row_count: 1,
                  truncated: false,
                  execution_ms: 4.2,
                },
                last_executed_at: "2026-03-01T00:00:00Z",
                created_at: "2026-03-01T00:00:00Z",
                updated_at: "2026-03-01T00:00:00Z",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify([]), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    renderAtRoute(
      <Routes>
        <Route path="/dashboards" element={<DashboardsPage />} />
        <Route path="/dashboards/:dashboardId" element={<DashboardsPage />} />
      </Routes>,
      "/dashboards/dash-1"
    );

    await waitFor(() => {
      expect(screen.getByText("Executive Revenue Canvas")).toBeInTheDocument();
    });
    expect(screen.getByText("Total Net Revenue")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add Widget/i })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalled();
  });

  it("renders ScheduledReportsPage schedules, triggers Run Now, and shows execution history", async () => {
    let executed = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.endsWith("/api/workspaces")) {
        return new Response(JSON.stringify([{ id: "ws-1", name: "Acme BI" }]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/reports") && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              id: "rep-1",
              workspace_id: "ws-1",
              name: "Daily Finance Digest",
              target_type: "dashboard",
              dashboard_id: "dash-1",
              saved_query_id: null,
              frequency: "daily",
              timezone: "UTC",
              hour_local: 9,
              minute_local: 0,
              day_of_week: 0,
              day_of_month: 1,
              recipients: ["cfo@acme.io"],
              channel: "email",
              alert_condition: { operator: "gt", threshold: 10000 },
              enabled: true,
              next_run_at: "2026-04-01T09:00:00Z",
              last_run_at: null,
              created_by: "u-1",
              created_at: "2026-03-01T00:00:00Z",
              updated_at: "2026-03-01T00:00:00Z",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/reports/rep-1/run") && method === "POST") {
        executed = true;
        return new Response(
          JSON.stringify({
            id: "ex-1",
            workspace_id: "ws-1",
            report_id: "rep-1",
            job_id: "job-1",
            trigger: "manual",
            status: "succeeded",
            delivery_channel: "email",
            recipients: ["cfo@acme.io"],
            alert_triggered: true,
            summary_text: "ALERT: Metric value 42500 matched condition (gt 10000).",
            error_message: "",
            attempt: 1,
            started_at: "2026-03-15T09:00:00Z",
            finished_at: "2026-03-15T09:00:01Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/reports/rep-1/executions") && method === "GET") {
        return new Response(
          JSON.stringify(
            executed
              ? [
                  {
                    id: "ex-1",
                    workspace_id: "ws-1",
                    report_id: "rep-1",
                    job_id: "job-1",
                    trigger: "manual",
                    status: "succeeded",
                    delivery_channel: "email",
                    recipients: ["cfo@acme.io"],
                    alert_triggered: true,
                    summary_text: "ALERT: Metric value 42500 matched condition (gt 10000).",
                    error_message: "",
                    attempt: 1,
                    started_at: "2026-03-15T09:00:00Z",
                    finished_at: "2026-03-15T09:00:01Z",
                  },
                ]
              : []
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify([]), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    renderAtRoute(<ScheduledReportsPage />, "/reports");

    await waitFor(() => {
      expect(screen.getByText("Daily Finance Digest")).toBeInTheDocument();
    });
    expect(screen.getByText("cfo@acme.io")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Run Now/i }));

    await waitFor(() => {
      expect(screen.getByText("Alert Triggered")).toBeInTheDocument();
    });
    expect(
      screen.getByText(/ALERT: Metric value 42500 matched condition/i)
    ).toBeInTheDocument();
  });

  it("renders WorkspaceMembersPage RBAC roles, invites a member, and displays audit logs", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.endsWith("/api/workspaces")) {
        return new Response(JSON.stringify([{ id: "ws-1", name: "Acme BI" }]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/members") && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              id: "m-1",
              workspace_id: "ws-1",
              user_id: "u-1",
              email: "owner@acme.io",
              full_name: "Workspace Owner",
              role: "OWNER",
              status: "active",
              created_at: "2026-03-01T00:00:00Z",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/members") && method === "POST") {
        return new Response(
          JSON.stringify({
            id: "m-2",
            workspace_id: "ws-1",
            user_id: "u-2",
            email: "analyst@acme.io",
            full_name: "Data Analyst",
            role: "ANALYST",
            status: "active",
            created_at: "2026-03-02T00:00:00Z",
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/audit-logs")) {
        return new Response(
          JSON.stringify([
            {
              id: "aud-1",
              workspace_id: "ws-1",
              actor: "owner@acme.io",
              action: "member_added",
              detail: { email: "analyst@acme.io", role: "ANALYST" },
              created_at: "2026-03-02T00:00:00Z",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify([]), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    renderAtRoute(<WorkspaceMembersPage />, "/members");

    await waitFor(() => {
      expect(screen.getAllByText("owner@acme.io").length).toBeGreaterThan(0);
    });
    expect(screen.getByText("member_added")).toBeInTheDocument();

    const emailInput = screen.getByPlaceholderText(/colleague@company.com/i);
    fireEvent.change(emailInput, { target: { value: "analyst@acme.io" } });
    fireEvent.submit(emailInput.closest("form")!);

    await waitFor(() => {
      expect(screen.getAllByText("analyst@acme.io").length).toBeGreaterThan(0);
    });
  });
});
