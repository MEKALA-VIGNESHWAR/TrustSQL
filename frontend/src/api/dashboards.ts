import { authHeaders, isMockModeEnabled, resolveWorkspaceId } from "@/api/ask";

export type WidgetType = "kpi" | "line" | "bar" | "pie" | "area" | "table";

export interface SavedQueryRecord {
  id: string;
  workspace_id: string;
  source_id: string;
  query_log_id: string | null;
  name: string;
  description: string;
  question: string;
  sql: string;
  default_chart_type: WidgetType;
  date_column: string;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface WidgetResultData {
  columns: string[];
  rows: Array<Record<string, unknown>>;
  row_count: number;
  truncated: boolean;
  execution_ms: number;
  error?: string | null;
}

export interface DashboardWidgetRecord {
  id: string;
  workspace_id: string;
  dashboard_id: string;
  saved_query_id: string | null;
  source_id: string;
  title: string;
  widget_type: WidgetType;
  sql: string;
  chart_config: Record<string, unknown>;
  position: number;
  width_cols: number;
  result: WidgetResultData | null;
  last_executed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface DashboardSummary {
  id: string;
  workspace_id: string;
  name: string;
  description: string;
  is_shared: boolean;
  widget_count: number;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface DashboardDetail {
  id: string;
  workspace_id: string;
  name: string;
  description: string;
  is_shared: boolean;
  layout: Record<string, unknown>;
  widgets: DashboardWidgetRecord[];
  created_by: string;
  created_at: string;
  updated_at: string;
}

export async function listSavedQueries(): Promise<SavedQueryRecord[]> {
  if (isMockModeEnabled()) return [];
  const wsId = await resolveWorkspaceId();
  if (!wsId) return [];
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/saved-queries`,
    { headers: authHeaders() }
  );
  if (!res.ok) return [];
  return (await res.json()) as SavedQueryRecord[];
}

export async function createSavedQuery(payload: {
  source_id: string;
  query_log_id?: string | null;
  name: string;
  description?: string;
  question?: string;
  sql: string;
  default_chart_type?: WidgetType;
  date_column?: string;
}): Promise<SavedQueryRecord> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/saved-queries`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(payload),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to save query (${res.status}).`);
  }
  return (await res.json()) as SavedQueryRecord;
}

export async function listDashboards(): Promise<DashboardSummary[]> {
  if (isMockModeEnabled()) return [];
  const wsId = await resolveWorkspaceId();
  if (!wsId) return [];
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards`,
    { headers: authHeaders() }
  );
  if (!res.ok) return [];
  return (await res.json()) as DashboardSummary[];
}

export async function createDashboard(payload: {
  name: string;
  description?: string;
  is_shared?: boolean;
}): Promise<DashboardDetail> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(payload),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to create dashboard (${res.status}).`);
  }
  return (await res.json()) as DashboardDetail;
}

export async function getDashboard(dashboardId: string): Promise<DashboardDetail> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards/${encodeURIComponent(dashboardId)}`,
    { headers: authHeaders() }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to load dashboard (${res.status}).`);
  }
  return (await res.json()) as DashboardDetail;
}

export async function updateDashboard(
  dashboardId: string,
  updates: { name?: string; description?: string; is_shared?: boolean }
): Promise<DashboardDetail> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards/${encodeURIComponent(dashboardId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(updates),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to update dashboard (${res.status}).`);
  }
  return (await res.json()) as DashboardDetail;
}

export async function deleteDashboard(dashboardId: string): Promise<void> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards/${encodeURIComponent(dashboardId)}`,
    {
      method: "DELETE",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to delete dashboard (${res.status}).`);
  }
}

export async function addDashboardWidget(
  dashboardId: string,
  payload: {
    title: string;
    widget_type: WidgetType;
    saved_query_id?: string;
    source_id?: string;
    sql?: string;
    chart_config?: Record<string, unknown>;
    width_cols?: number;
  }
): Promise<DashboardWidgetRecord> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards/${encodeURIComponent(dashboardId)}/widgets`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(payload),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to add widget (${res.status}).`);
  }
  return (await res.json()) as DashboardWidgetRecord;
}

export async function updateDashboardWidget(
  dashboardId: string,
  widgetId: string,
  updates: {
    title?: string;
    widget_type?: WidgetType;
    width_cols?: number;
    chart_config?: Record<string, unknown>;
  }
): Promise<DashboardWidgetRecord> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards/${encodeURIComponent(dashboardId)}/widgets/${encodeURIComponent(widgetId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(updates),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to update widget (${res.status}).`);
  }
  return (await res.json()) as DashboardWidgetRecord;
}

export async function reorderDashboardWidgets(
  dashboardId: string,
  widgetIds: string[]
): Promise<DashboardDetail> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards/${encodeURIComponent(dashboardId)}/widgets/reorder`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ widget_ids: widgetIds }),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to reorder widgets (${res.status}).`);
  }
  return (await res.json()) as DashboardDetail;
}

export async function removeDashboardWidget(
  dashboardId: string,
  widgetId: string
): Promise<void> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards/${encodeURIComponent(dashboardId)}/widgets/${encodeURIComponent(widgetId)}`,
    {
      method: "DELETE",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to remove widget (${res.status}).`);
  }
}

export async function executeDashboard(
  dashboardId: string,
  filters?: { date_from?: string; date_to?: string }
): Promise<DashboardDetail> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const body: Record<string, string> = {};
  if (filters?.date_from) body.date_from = filters.date_from;
  if (filters?.date_to) body.date_to = filters.date_to;
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/dashboards/${encodeURIComponent(dashboardId)}/execute`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to execute dashboard (${res.status}).`);
  }
  return (await res.json()) as DashboardDetail;
}

export async function saveAnswerToDashboard(params: {
  sourceId: string;
  queryLogId: string;
  question: string;
  sql: string;
  widgetType: WidgetType;
  dashboardId?: string;
  dashboardName?: string;
}): Promise<{ dashboardId: string; widgetId: string }> {
  if (isMockModeEnabled()) {
    return { dashboardId: "mock_dash_1", widgetId: "mock_widget_1" };
  }
  let targetDashId = params.dashboardId || "";
  if (!targetDashId) {
    const existing = await listDashboards();
    if (existing.length > 0 && !params.dashboardName) {
      targetDashId = existing[0].id;
    } else {
      const created = await createDashboard({
        name: params.dashboardName || "Executive Analytics",
        description: "Live verified queries and KPIs",
        is_shared: true,
      });
      targetDashId = created.id;
    }
  }

  const sq = await createSavedQuery({
    source_id: params.sourceId,
    query_log_id: params.queryLogId,
    name: params.question.slice(0, 140),
    question: params.question,
    sql: params.sql,
    default_chart_type: params.widgetType,
  });

  const widget = await addDashboardWidget(targetDashId, {
    title: params.question.slice(0, 140),
    widget_type: params.widgetType,
    saved_query_id: sq.id,
    width_cols: params.widgetType === "kpi" ? 4 : 6,
  });
  return { dashboardId: targetDashId, widgetId: widget.id };
}
