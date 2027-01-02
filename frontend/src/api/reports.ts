import { authHeaders, isMockModeEnabled, resolveWorkspaceId } from "@/api/ask";

export type ReportTargetType = "dashboard" | "saved_query";
export type ReportFrequency = "daily" | "weekly" | "monthly";
export type ReportChannel = "email" | "slack" | "webhook";
export type AlertOperator = "gt" | "lt" | "gte" | "lte" | "eq";

export interface AlertConditionPayload {
  operator: AlertOperator;
  threshold: number;
}

export interface ScheduledReportRecord {
  id: string;
  workspace_id: string;
  name: string;
  target_type: ReportTargetType;
  dashboard_id: string | null;
  saved_query_id: string | null;
  frequency: ReportFrequency;
  timezone: string;
  hour_local: number;
  minute_local: number;
  day_of_week: number;
  day_of_month: number;
  recipients: string[];
  channel: ReportChannel;
  alert_condition: {
    operator?: AlertOperator;
    threshold?: number;
  };
  enabled: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface ReportExecutionRecord {
  id: string;
  workspace_id: string;
  report_id: string;
  job_id: string | null;
  trigger: string;
  status: string;
  delivery_channel: string;
  recipients: string[];
  alert_triggered: boolean;
  summary_text: string;
  error_message: string;
  attempt: number;
  started_at: string;
  finished_at: string | null;
}

export interface BackgroundJobRecord {
  id: string;
  workspace_id: string;
  job_type: string;
  idempotency_key: string;
  status: string;
  attempts: number;
  max_attempts: number;
  cancel_requested: boolean;
  error_message: string;
  scheduled_for: string;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export async function listScheduledReports(): Promise<ScheduledReportRecord[]> {
  if (isMockModeEnabled()) return [];
  const wsId = await resolveWorkspaceId();
  if (!wsId) return [];
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/reports`,
    { headers: authHeaders() }
  );
  if (!res.ok) return [];
  return (await res.json()) as ScheduledReportRecord[];
}

export async function createScheduledReport(payload: {
  name: string;
  target_type: ReportTargetType;
  dashboard_id?: string | null;
  saved_query_id?: string | null;
  frequency: ReportFrequency;
  timezone: string;
  hour_local: number;
  minute_local: number;
  day_of_week?: number;
  day_of_month?: number;
  recipients: string[];
  channel?: ReportChannel;
  alert_condition?: AlertConditionPayload | null;
  enabled?: boolean;
}): Promise<ScheduledReportRecord> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/reports`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(payload),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to create scheduled report (${res.status}).`);
  }
  return (await res.json()) as ScheduledReportRecord;
}

export async function updateScheduledReport(
  reportId: string,
  updates: {
    name?: string;
    frequency?: ReportFrequency;
    timezone?: string;
    hour_local?: number;
    minute_local?: number;
    day_of_week?: number;
    day_of_month?: number;
    recipients?: string[];
    enabled?: boolean;
    alert_condition?: AlertConditionPayload | null;
  }
): Promise<ScheduledReportRecord> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/reports/${encodeURIComponent(reportId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(updates),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to update scheduled report (${res.status}).`);
  }
  return (await res.json()) as ScheduledReportRecord;
}

export async function deleteScheduledReport(reportId: string): Promise<void> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/reports/${encodeURIComponent(reportId)}`,
    {
      method: "DELETE",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to delete scheduled report (${res.status}).`);
  }
}

export async function runScheduledReportNow(
  reportId: string
): Promise<ReportExecutionRecord> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/reports/${encodeURIComponent(reportId)}/run`,
    {
      method: "POST",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to run scheduled report (${res.status}).`);
  }
  return (await res.json()) as ReportExecutionRecord;
}

export async function listReportExecutions(
  reportId: string
): Promise<ReportExecutionRecord[]> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) return [];
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/reports/${encodeURIComponent(reportId)}/executions`,
    { headers: authHeaders() }
  );
  if (!res.ok) return [];
  return (await res.json()) as ReportExecutionRecord[];
}

export async function retryReportExecution(
  reportId: string,
  executionId: string
): Promise<ReportExecutionRecord> {
  const wsId = await resolveWorkspaceId();
  if (!wsId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/reports/${encodeURIComponent(reportId)}/executions/${encodeURIComponent(executionId)}/retry`,
    {
      method: "POST",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to retry report execution (${res.status}).`);
  }
  return (await res.json()) as ReportExecutionRecord;
}

export async function listWorkspaceJobs(): Promise<BackgroundJobRecord[]> {
  if (isMockModeEnabled()) return [];
  const wsId = await resolveWorkspaceId();
  if (!wsId) return [];
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/jobs`,
    { headers: authHeaders() }
  );
  if (!res.ok) return [];
  return (await res.json()) as BackgroundJobRecord[];
}
