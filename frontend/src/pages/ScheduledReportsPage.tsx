import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  BellRing,
  CalendarClock,
  CheckCircle2,
  Clock,
  Mail,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
} from "lucide-react";
import {
  listDashboards,
  listSavedQueries,
  type DashboardSummary,
  type SavedQueryRecord,
} from "@/api/dashboards";
import {
  createScheduledReport,
  deleteScheduledReport,
  listReportExecutions,
  listScheduledReports,
  retryReportExecution,
  runScheduledReportNow,
  updateScheduledReport,
  type AlertOperator,
  type ReportExecutionRecord,
  type ReportFrequency,
  type ReportTargetType,
  type ScheduledReportRecord,
} from "@/api/reports";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { EmptyState, ErrorState, LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

const COMMON_TIMEZONES = [
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Los_Angeles",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Kolkata",
  "Asia/Singapore",
  "Asia/Tokyo",
];

const WEEKDAYS = [
  { value: 0, label: "Monday" },
  { value: 1, label: "Tuesday" },
  { value: 2, label: "Wednesday" },
  { value: 3, label: "Thursday" },
  { value: 4, label: "Friday" },
  { value: 5, label: "Saturday" },
  { value: 6, label: "Sunday" },
];

function formatDateTime(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export function ScheduledReportsPage() {
  const { notify } = useToast();

  const [reports, setReports] = useState<ScheduledReportRecord[]>([]);
  const [dashboards, setDashboards] = useState<DashboardSummary[]>([]);
  const [savedQueries, setSavedQueries] = useState<SavedQueryRecord[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  // Create form state
  const [showCreate, setShowCreate] = useState<boolean>(false);
  const [name, setName] = useState<string>("");
  const [targetType, setTargetType] = useState<ReportTargetType>("dashboard");
  const [dashboardId, setDashboardId] = useState<string>("");
  const [savedQueryId, setSavedQueryId] = useState<string>("");
  const [frequency, setFrequency] = useState<ReportFrequency>("daily");
  const [timezone, setTimezone] = useState<string>("UTC");
  const [hourLocal, setHourLocal] = useState<number>(9);
  const [minuteLocal, setMinuteLocal] = useState<number>(0);
  const [dayOfWeek, setDayOfWeek] = useState<number>(0);
  const [dayOfMonth, setDayOfMonth] = useState<number>(1);
  const [recipientsRaw, setRecipientsRaw] = useState<string>("");
  const [enableAlert, setEnableAlert] = useState<boolean>(false);
  const [alertOp, setAlertOp] = useState<AlertOperator>("gt");
  const [alertThreshold, setAlertThreshold] = useState<string>("1000");
  const [submitting, setSubmitting] = useState<boolean>(false);

  // Active selection for Execution History
  const [selectedReportId, setSelectedReportId] = useState<string | null>(null);
  const [executions, setExecutions] = useState<ReportExecutionRecord[]>([]);
  const [execLoading, setExecLoading] = useState<boolean>(false);
  const [busyReportId, setBusyReportId] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [repRows, dashRows, sqRows] = await Promise.all([
        listScheduledReports(),
        listDashboards(),
        listSavedQueries(),
      ]);
      setReports(repRows);
      setDashboards(dashRows);
      setSavedQueries(sqRows);
      if (dashRows.length > 0) {
        setDashboardId((prev) => prev || dashRows[0].id);
      }
      if (sqRows.length > 0) {
        setSavedQueryId((prev) => prev || sqRows[0].id);
      }
      if (repRows.length > 0) {
        setSelectedReportId((prev) => prev ?? repRows[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load scheduled reports.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const loadExecutions = useCallback(async (reportId: string) => {
    setExecLoading(true);
    try {
      const rows = await listReportExecutions(reportId);
      setExecutions(rows);
    } finally {
      setExecLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedReportId) {
      void loadExecutions(selectedReportId);
    } else {
      setExecutions([]);
    }
  }, [selectedReportId, loadExecutions]);

  const handleCreateReport = async (e: FormEvent) => {
    e.preventDefault();
    const recipients = recipientsRaw
      .split(",")
      .map((r) => r.trim())
      .filter(Boolean);
    if (!name.trim()) {
      notify("Report name is required");
      return;
    }
    if (recipients.length === 0) {
      notify("Enter at least one recipient email");
      return;
    }
    if (targetType === "dashboard" && !dashboardId) {
      notify("Select a target dashboard");
      return;
    }
    if (targetType === "saved_query" && !savedQueryId) {
      notify("Select a target saved query");
      return;
    }

    setSubmitting(true);
    try {
      const created = await createScheduledReport({
        name: name.trim(),
        target_type: targetType,
        dashboard_id: targetType === "dashboard" ? dashboardId : null,
        saved_query_id: targetType === "saved_query" ? savedQueryId : null,
        frequency,
        timezone,
        hour_local: hourLocal,
        minute_local: minuteLocal,
        day_of_week: dayOfWeek,
        day_of_month: dayOfMonth,
        recipients,
        channel: "email",
        alert_condition: enableAlert
          ? { operator: alertOp, threshold: Number(alertThreshold) || 0 }
          : null,
        enabled: true,
      });
      setReports((prev) => [created, ...prev]);
      setSelectedReportId(created.id);
      setShowCreate(false);
      setName("");
      setRecipientsRaw("");
      notify("Scheduled report created", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not create report");
    } finally {
      setSubmitting(false);
    }
  };

  const handleToggleEnabled = async (rep: ScheduledReportRecord) => {
    setBusyReportId(rep.id);
    try {
      const updated = await updateScheduledReport(rep.id, {
        enabled: !rep.enabled,
      });
      setReports((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
      notify(updated.enabled ? "Schedule enabled" : "Schedule paused", "info");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to update schedule");
    } finally {
      setBusyReportId(null);
    }
  };

  const handleRunNow = async (rep: ScheduledReportRecord) => {
    setBusyReportId(rep.id);
    try {
      const exec = await runScheduledReportNow(rep.id);
      setSelectedReportId(rep.id);
      await loadExecutions(rep.id);
      await loadAll();
      notify(
        exec.alert_triggered
          ? "Report executed — Alert threshold triggered!"
          : "Report executed & delivered",
        exec.status === "succeeded" ? "success" : "info"
      );
    } catch (err) {
      notify(err instanceof Error ? err.message : "Report execution failed");
    } finally {
      setBusyReportId(null);
    }
  };

  const handleRetryExecution = async (exec: ReportExecutionRecord) => {
    setBusyReportId(exec.report_id);
    try {
      await retryReportExecution(exec.report_id, exec.id);
      await loadExecutions(exec.report_id);
      notify("Retried failed execution", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Retry failed");
    } finally {
      setBusyReportId(null);
    }
  };

  const handleDeleteReport = async (rep: ScheduledReportRecord) => {
    setBusyReportId(rep.id);
    try {
      await deleteScheduledReport(rep.id);
      setReports((prev) => prev.filter((r) => r.id !== rep.id));
      if (selectedReportId === rep.id) {
        setSelectedReportId(null);
      }
      notify("Scheduled report deleted", "info");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not delete report");
    } finally {
      setBusyReportId(null);
    }
  };

  const selectedReport = reports.find((r) => r.id === selectedReportId) ?? null;

  return (
    <PageContainer className="space-y-6">
      <PageHeading
        title="Scheduled Reports"
        description="Automate read-only dashboard and query deliveries on daily, weekly, or monthly schedules with metric threshold alerts."
        actions={
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void loadAll()}
              disabled={loading}
            >
              <RefreshCw className={cn("mr-1.5 h-3.5 w-3.5", loading && "animate-spin")} />
              Refresh
            </Button>
            <Button
              variant="default"
              size="sm"
              onClick={() => setShowCreate((prev) => !prev)}
            >
              <Plus className="mr-1.5 h-3.5 w-3.5" />
              New Schedule
            </Button>
          </div>
        }
      />

      {showCreate && (
        <form
          onSubmit={handleCreateReport}
          className="space-y-4 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-sm"
        >
          <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
            <div>
              <h3 className="text-sm font-semibold text-[var(--fg)]">
                Configure Scheduled Report & Alert
              </h3>
              <p className="text-xs text-[var(--fg-muted)]">
                Executes strictly via read-only validated SQL and delivers summaries to recipients.
              </p>
            </div>
            <Badge variant="info">Email Delivery</Badge>
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg-muted)]">
                Report Name
              </label>
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Executive Revenue Digest"
                required
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg-muted)]">
                Recipients (comma-separated emails)
              </label>
              <Input
                value={recipientsRaw}
                onChange={(e) => setRecipientsRaw(e.target.value)}
                placeholder="finance@company.com, ops@company.com"
                required
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg-muted)]">
                Analytics Target Type
              </label>
              <select
                value={targetType}
                onChange={(e) => setTargetType(e.target.value as ReportTargetType)}
                className="h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 text-sm text-[var(--fg)]"
              >
                <option value="dashboard">BI Dashboard</option>
                <option value="saved_query">Saved Query</option>
              </select>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg-muted)]">
                {targetType === "dashboard" ? "Select Dashboard" : "Select Saved Query"}
              </label>
              {targetType === "dashboard" ? (
                <select
                  value={dashboardId}
                  onChange={(e) => setDashboardId(e.target.value)}
                  className="h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 text-sm text-[var(--fg)]"
                >
                  <option value="">-- Choose a dashboard --</option>
                  {dashboards.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name} ({d.widget_count} widgets)
                    </option>
                  ))}
                </select>
              ) : (
                <select
                  value={savedQueryId}
                  onChange={(e) => setSavedQueryId(e.target.value)}
                  className="h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 text-sm text-[var(--fg)]"
                >
                  <option value="">-- Choose a saved query --</option>
                  {savedQueries.map((sq) => (
                    <option key={sq.id} value={sq.id}>
                      {sq.name}
                    </option>
                  ))}
                </select>
              )}
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg-muted)]">
                Cadence
              </label>
              <select
                value={frequency}
                onChange={(e) => setFrequency(e.target.value as ReportFrequency)}
                className="h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 text-sm text-[var(--fg)]"
              >
                <option value="daily">Daily</option>
                <option value="weekly">Weekly</option>
                <option value="monthly">Monthly</option>
              </select>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--fg-muted)]">
                Timezone
              </label>
              <select
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
                className="h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 text-sm text-[var(--fg)]"
              >
                {COMMON_TIMEZONES.map((tz) => (
                  <option key={tz} value={tz}>
                    {tz}
                  </option>
                ))}
              </select>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-muted)]">
                  Hour (0–23)
                </label>
                <Input
                  type="number"
                  min={0}
                  max={23}
                  value={hourLocal}
                  onChange={(e) => setHourLocal(Number(e.target.value))}
                />
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-muted)]">
                  Minute (0–59)
                </label>
                <Input
                  type="number"
                  min={0}
                  max={59}
                  value={minuteLocal}
                  onChange={(e) => setMinuteLocal(Number(e.target.value))}
                />
              </div>
            </div>

            {frequency === "weekly" && (
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-muted)]">
                  Day of Week
                </label>
                <select
                  value={dayOfWeek}
                  onChange={(e) => setDayOfWeek(Number(e.target.value))}
                  className="h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 text-sm text-[var(--fg)]"
                >
                  {WEEKDAYS.map((d) => (
                    <option key={d.value} value={d.value}>
                      {d.label}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {frequency === "monthly" && (
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--fg-muted)]">
                  Day of Month (1–28)
                </label>
                <Input
                  type="number"
                  min={1}
                  max={28}
                  value={dayOfMonth}
                  onChange={(e) => setDayOfMonth(Number(e.target.value))}
                />
              </div>
            )}
          </div>

          <div className="rounded-lg border border-[var(--border)] bg-[var(--bg)] p-3">
            <label className="flex items-center gap-2 text-xs font-medium text-[var(--fg)]">
              <input
                type="checkbox"
                checked={enableAlert}
                onChange={(e) => setEnableAlert(e.target.checked)}
              />
              <BellRing className="h-3.5 w-3.5 text-[var(--accent)]" />
              Trigger threshold alert banner when primary metric matches condition
            </label>
            {enableAlert && (
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <select
                  value={alertOp}
                  onChange={(e) => setAlertOp(e.target.value as AlertOperator)}
                  className="h-8 rounded-md border border-[var(--border)] bg-[var(--surface)] px-2.5 text-xs text-[var(--fg)]"
                >
                  <option value="gt">Greater than (&gt;)</option>
                  <option value="gte">Greater or equal (&ge;)</option>
                  <option value="lt">Less than (&lt;)</option>
                  <option value="lte">Less or equal (&le;)</option>
                  <option value="eq">Equals (=)</option>
                </select>
                <Input
                  type="number"
                  step="any"
                  value={alertThreshold}
                  onChange={(e) => setAlertThreshold(e.target.value)}
                  className="h-8 w-40 text-xs"
                  placeholder="Threshold"
                />
              </div>
            )}
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setShowCreate(false)}
            >
              Cancel
            </Button>
            <Button type="submit" variant="default" size="sm" disabled={submitting}>
              {submitting ? "Saving..." : "Save Schedule"}
            </Button>
          </div>
        </form>
      )}

      {loading ? (
        <LoadingState label="Loading scheduled reports..." />
      ) : error ? (
        <ErrorState title="Could not load reports" message={error} onRetry={() => void loadAll()} />
      ) : reports.length === 0 ? (
        <EmptyState
          icon={<CalendarClock className="h-5 w-5" />}
          title="No scheduled reports yet"
          description="Create a recurring report for any BI dashboard or saved query to deliver verified metrics and threshold alerts automatically."
          action={
            <Button variant="default" size="sm" onClick={() => setShowCreate(true)}>
              <Plus className="mr-1.5 h-3.5 w-3.5" />
              Create First Schedule
            </Button>
          }
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-12">
          <div className="space-y-3 lg:col-span-7">
            {reports.map((rep) => {
              const isSelected = rep.id === selectedReportId;
              const isBusy = busyReportId === rep.id;
              return (
                <div
                  key={rep.id}
                  onClick={() => setSelectedReportId(rep.id)}
                  className={cn(
                    "cursor-pointer rounded-xl border p-4 transition-colors",
                    isSelected
                      ? "border-[var(--accent)] bg-[var(--surface)] shadow-sm"
                      : "border-[var(--border)] bg-[var(--surface)]/70 hover:border-[var(--fg-muted)]/40"
                  )}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-[var(--fg)]">
                          {rep.name}
                        </span>
                        <Badge variant={rep.enabled ? "success" : "neutral"}>
                          {rep.enabled ? "Enabled" : "Paused"}
                        </Badge>
                        <Badge variant="info">{rep.frequency}</Badge>
                        {rep.alert_condition?.operator && (
                          <Badge variant="warning">
                            Alert: {rep.alert_condition.operator}{" "}
                            {rep.alert_condition.threshold}
                          </Badge>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-3 text-xs text-[var(--fg-muted)]">
                        <span className="inline-flex items-center gap-1">
                          <Clock className="h-3 w-3" />
                          {String(rep.hour_local).padStart(2, "0")}:
                          {String(rep.minute_local).padStart(2, "0")} ({rep.timezone})
                        </span>
                        <span className="inline-flex items-center gap-1">
                          <Mail className="h-3 w-3" />
                          {rep.recipients.join(", ")}
                        </span>
                      </div>
                      <div className="text-[11px] text-[var(--fg-muted)]">
                        Next run: {formatDateTime(rep.next_run_at)} · Last run:{" "}
                        {formatDateTime(rep.last_run_at)}
                      </div>
                    </div>

                    <div
                      className="flex items-center gap-1.5"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={isBusy}
                        onClick={() => void handleRunNow(rep)}
                        title="Run Immediately"
                      >
                        <Play className="mr-1 h-3.5 w-3.5" />
                        Run Now
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={isBusy}
                        onClick={() => void handleToggleEnabled(rep)}
                        title={rep.enabled ? "Pause schedule" : "Enable schedule"}
                      >
                        {rep.enabled ? (
                          <Pause className="h-3.5 w-3.5" />
                        ) : (
                          <Play className="h-3.5 w-3.5" />
                        )}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={isBusy}
                        onClick={() => void handleDeleteReport(rep)}
                        title="Delete schedule"
                      >
                        <Trash2 className="h-3.5 w-3.5 text-red-500" />
                      </Button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4 lg:col-span-5">
            <div className="mb-3 flex items-center justify-between border-b border-[var(--border)] pb-2.5">
              <div>
                <h3 className="text-sm font-semibold text-[var(--fg)]">
                  Execution History
                </h3>
                <p className="text-xs text-[var(--fg-muted)]">
                  {selectedReport
                    ? `Deliveries & alerts for "${selectedReport.name}"`
                    : "Select a schedule to inspect executions"}
                </p>
              </div>
              {selectedReport && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => void loadExecutions(selectedReport.id)}
                  disabled={execLoading}
                >
                  <RefreshCw
                    className={cn("h-3.5 w-3.5", execLoading && "animate-spin")}
                  />
                </Button>
              )}
            </div>

            {execLoading ? (
              <LoadingState label="Loading runs..." />
            ) : executions.length === 0 ? (
              <p className="py-8 text-center text-xs text-[var(--fg-muted)]">
                No executions recorded yet. Click &ldquo;Run Now&rdquo; to trigger an immediate delivery.
              </p>
            ) : (
              <div className="space-y-2.5">
                {executions.map((ex) => (
                  <div
                    key={ex.id}
                    className="rounded-lg border border-[var(--border)] bg-[var(--bg)] p-3 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        {ex.status === "succeeded" ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                        ) : (
                          <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />
                        )}
                        <Badge
                          variant={
                            ex.status === "succeeded"
                              ? "success"
                              : ex.status === "failed"
                                ? "danger"
                                : "info"
                          }
                        >
                          {ex.status}
                        </Badge>
                        <span className="text-[var(--fg-muted)]">
                          ({ex.trigger} · attempt #{ex.attempt})
                        </span>
                        {ex.alert_triggered && (
                          <Badge variant="warning">Alert Triggered</Badge>
                        )}
                      </div>
                      {ex.status === "failed" && (
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => void handleRetryExecution(ex)}
                        >
                          <RotateCcw className="mr-1 h-3 w-3" />
                          Retry
                        </Button>
                      )}
                    </div>
                    {ex.summary_text && (
                      <p className="mt-1.5 text-[var(--fg)]">{ex.summary_text}</p>
                    )}
                    {ex.error_message && (
                      <p className="mt-1.5 text-red-500">{ex.error_message}</p>
                    )}
                    <div className="mt-1 text-[11px] text-[var(--fg-muted)]">
                      {formatDateTime(ex.started_at)} → {formatDateTime(ex.finished_at)}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </PageContainer>
  );
}
