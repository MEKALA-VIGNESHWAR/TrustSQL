import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  Calendar,
  Download,
  Edit3,
  Globe,
  LayoutGrid,
  Lock,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { listWorkspaceSources, type WorkspaceSourceSummary } from "@/api/ask";
import {
  addDashboardWidget,
  createDashboard,
  deleteDashboard,
  executeDashboard,
  getDashboard,
  listDashboards,
  listSavedQueries,
  removeDashboardWidget,
  reorderDashboardWidgets,
  updateDashboard,
  updateDashboardWidget,
  type DashboardDetail,
  type DashboardSummary,
  type DashboardWidgetRecord,
  type SavedQueryRecord,
  type WidgetType,
} from "@/api/dashboards";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { EmptyState, ErrorState, LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatMeasureValue } from "@/lib/chartInference";
import { cn } from "@/lib/utils";

const CHART_PALETTE = [
  "var(--chart-1)",
  "var(--chart-2)",
  "var(--chart-3)",
  "var(--chart-4)",
  "var(--chart-5)",
  "var(--chart-6)",
];

const WIDGET_TYPES: WidgetType[] = ["kpi", "bar", "line", "area", "pie", "table"];

function pickAxes(
  columns: string[],
  rows: Array<Record<string, unknown>>,
  config: Record<string, unknown>
): { xKey: string; yKeys: string[] } {
  const cfgX = typeof config.x_key === "string" ? config.x_key : "";
  const cfgY = typeof config.y_key === "string" ? config.y_key : "";
  const sample = rows[0] ?? {};
  const numCols = columns.filter((c) => typeof sample[c] === "number");
  const nonNumCols = columns.filter((c) => typeof sample[c] !== "number");

  const xKey =
    (cfgX && columns.includes(cfgX) ? cfgX : "") ||
    nonNumCols[0] ||
    columns[0] ||
    "";
  const yKeys =
    cfgY && columns.includes(cfgY)
      ? [cfgY]
      : numCols.length > 0
        ? numCols.slice(0, 2)
        : columns.slice(1, 2);
  return { xKey, yKeys };
}

function WidgetVisual({ widget }: { widget: DashboardWidgetRecord }) {
  const res = widget.result;
  if (!res) {
    return (
      <p className="py-8 text-center text-caption text-text-muted">
        Click &ldquo;Refresh Live Data&rdquo; to execute this widget query.
      </p>
    );
  }
  if (res.error) {
    return (
      <div className="rounded-md border border-danger/30 bg-danger-soft p-3 text-caption text-danger">
        {res.error}
      </div>
    );
  }
  if (res.rows.length === 0 || res.columns.length === 0) {
    return (
      <p className="py-8 text-center text-caption text-text-muted">
        Query returned 0 rows for the active date range.
      </p>
    );
  }

  const { xKey, yKeys } = pickAxes(res.columns, res.rows, widget.chart_config);
  const primaryY = yKeys[0] || res.columns[0];

  if (widget.widget_type === "kpi") {
    const rawVal = res.rows[0]?.[primaryY];
    const displayVal =
      typeof rawVal === "number"
        ? formatMeasureValue(primaryY, rawVal)
        : String(rawVal ?? "—");
    return (
      <div className="py-4">
        <div className="text-caption uppercase tracking-wider text-text-muted">
          {primaryY.replace(/_/g, " ")}
        </div>
        <div className="mt-1.5 text-kpi font-semibold tabular-nums text-text">
          {displayVal}
        </div>
      </div>
    );
  }

  if (widget.widget_type === "table") {
    return (
      <div className="max-h-64 overflow-auto">
        <table className="w-full text-left text-caption">
          <thead className="border-b border-border text-text-muted">
            <tr>
              {res.columns.map((c) => (
                <th key={c} className="whitespace-nowrap py-1.5 pr-3 font-mono">
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {res.rows.slice(0, 25).map((r, idx) => (
              <tr key={idx}>
                {res.columns.map((c) => (
                  <td key={c} className="whitespace-nowrap py-1.5 pr-3 text-text">
                    {r[c] === null || r[c] === undefined ? "—" : String(r[c])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  if (widget.widget_type === "pie") {
    const pieData = res.rows.slice(0, 8).map((r) => ({
      name: String(r[xKey] ?? "—"),
      value: Number(r[primaryY] ?? 0),
    }));
    return (
      <div className="h-56 w-full">
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Pie
              data={pieData}
              dataKey="value"
              nameKey="name"
              outerRadius={78}
              label={({ name }) => String(name)}
            >
              {pieData.map((_entry, index) => (
                <Cell
                  key={index}
                  fill={CHART_PALETTE[index % CHART_PALETTE.length]}
                />
              ))}
            </Pie>
            <Tooltip />
            <Legend wrapperStyle={{ fontSize: "11px" }} />
          </PieChart>
        </ResponsiveContainer>
      </div>
    );
  }

  if (widget.widget_type === "area") {
    return (
      <div className="h-56 w-full">
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={res.rows}>
            <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
            <XAxis dataKey={xKey} tick={{ fontSize: 11 }} />
            <YAxis tick={{ fontSize: 11 }} />
            <Tooltip />
            {yKeys.map((yk, idx) => (
              <Area
                key={yk}
                type="monotone"
                dataKey={yk}
                stroke={CHART_PALETTE[idx % CHART_PALETTE.length]}
                fill={CHART_PALETTE[idx % CHART_PALETTE.length]}
                fillOpacity={0.2}
              />
            ))}
          </AreaChart>
        </ResponsiveContainer>
      </div>
    );
  }

  if (widget.widget_type === "line") {
    return (
      <div className="h-56 w-full">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={res.rows}>
            <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
            <XAxis dataKey={xKey} tick={{ fontSize: 11 }} />
            <YAxis tick={{ fontSize: 11 }} />
            <Tooltip />
            {yKeys.map((yk, idx) => (
              <Line
                key={yk}
                type="monotone"
                dataKey={yk}
                stroke={CHART_PALETTE[idx % CHART_PALETTE.length]}
                strokeWidth={2}
                dot={{ r: 3 }}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    );
  }

  return (
    <div className="h-56 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={res.rows.slice(0, 20)}>
          <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
          <XAxis dataKey={xKey} tick={{ fontSize: 11 }} />
          <YAxis tick={{ fontSize: 11 }} />
          <Tooltip />
          {yKeys.map((yk, idx) => (
            <Bar
              key={yk}
              dataKey={yk}
              fill={CHART_PALETTE[idx % CHART_PALETTE.length]}
              radius={[4, 4, 0, 0]}
            />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function DashboardsPage() {
  const { dashboardId } = useParams<{ dashboardId: string }>();
  const navigate = useNavigate();
  const { notify } = useToast();

  const [list, setList] = useState<DashboardSummary[]>([]);
  const [detail, setDetail] = useState<DashboardDetail | null>(null);
  const [savedQueries, setSavedQueries] = useState<SavedQueryRecord[]>([]);
  const [sources, setSources] = useState<WorkspaceSourceSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [creating, setCreating] = useState(false);

  const [renaming, setRenaming] = useState(false);
  const [renameText, setRenameText] = useState("");
  const [executing, setExecuting] = useState(false);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  // Add widget composer state
  const [showAddWidget, setShowAddWidget] = useState(false);
  const [wTitle, setWTitle] = useState("");
  const [wType, setWType] = useState<WidgetType>("bar");
  const [wWidth, setWWidth] = useState(6);
  const [wSavedId, setWSavedId] = useState("");
  const [wSourceId, setWSourceId] = useState("");
  const [wSql, setWSql] = useState("");
  const [wDateCol, setWDateCol] = useState("");
  const [addingWidget, setAddingWidget] = useState(false);

  const loadList = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const items = await listDashboards();
      setList(items);
      setDetail(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dashboards.");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadDetailView = useCallback(async (id: string) => {
    setLoading(true);
    setError(null);
    try {
      const [d, sqs, srcs] = await Promise.all([
        getDashboard(id),
        listSavedQueries(),
        listWorkspaceSources(),
      ]);
      setDetail(d);
      setRenameText(d.name);
      setSavedQueries(sqs);
      setSources(srcs);
      if (srcs.length > 0) {
        setWSourceId((prev) => prev || srcs[0].id);
      }
      if (d.widgets.some((w) => !w.result)) {
        const refreshed = await executeDashboard(id);
        setDetail(refreshed);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dashboard.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (dashboardId) {
      void loadDetailView(dashboardId);
    } else {
      void loadList();
    }
  }, [dashboardId, loadDetailView, loadList]);

  const handleCreateDashboard = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setCreating(true);
    try {
      const created = await createDashboard({
        name: newName.trim(),
        description: newDesc.trim(),
        is_shared: true,
      });
      setNewName("");
      setNewDesc("");
      notify(`Created dashboard "${created.name}".`, "success");
      navigate(`/dashboards/${created.id}`);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not create dashboard.");
    } finally {
      setCreating(false);
    }
  };

  const handleExecuteLive = async () => {
    if (!detail) return;
    setExecuting(true);
    try {
      const updated = await executeDashboard(detail.id, {
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
      });
      setDetail(updated);
      notify("Dashboard widgets refreshed with live read-only SQL.", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Live refresh failed.");
    } finally {
      setExecuting(false);
    }
  };

  const handleRenameDashboard = async () => {
    if (!detail || !renameText.trim()) return;
    try {
      const updated = await updateDashboard(detail.id, { name: renameText.trim() });
      setDetail(updated);
      setRenaming(false);
      notify("Dashboard renamed.", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Rename failed.");
    }
  };

  const handleToggleShare = async () => {
    if (!detail) return;
    try {
      const updated = await updateDashboard(detail.id, {
        is_shared: !detail.is_shared,
      });
      setDetail(updated);
      notify(
        updated.is_shared
          ? "Shared with workspace members."
          : "Set to private.",
        "success"
      );
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not update sharing.");
    }
  };

  const handleDeleteDashboard = async (id: string) => {
    try {
      await deleteDashboard(id);
      notify("Dashboard deleted.", "success");
      if (dashboardId) {
        navigate("/dashboards");
      } else {
        setList((prev) => prev.filter((d) => d.id !== id));
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : "Delete failed.");
    }
  };

  const handleAddWidget = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!detail || !wTitle.trim()) return;
    setAddingWidget(true);
    try {
      const created = await addDashboardWidget(detail.id, {
        title: wTitle.trim(),
        widget_type: wType,
        saved_query_id: wSavedId || undefined,
        source_id: wSavedId ? undefined : wSourceId,
        sql: wSavedId ? undefined : wSql,
        width_cols: wWidth,
        chart_config: wDateCol.trim() ? { date_column: wDateCol.trim() } : {},
      });
      setDetail((prev) =>
        prev ? { ...prev, widgets: [...prev.widgets, created] } : prev
      );
      setWTitle("");
      setWSql("");
      setWDateCol("");
      setShowAddWidget(false);
      notify(`Added "${created.title}".`, "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not add widget.");
    } finally {
      setAddingWidget(false);
    }
  };

  const handleChangeWidgetType = async (
    widget: DashboardWidgetRecord,
    nextType: WidgetType
  ) => {
    if (!detail) return;
    try {
      const updated = await updateDashboardWidget(detail.id, widget.id, {
        widget_type: nextType,
      });
      setDetail((prev) =>
        prev
          ? {
              ...prev,
              widgets: prev.widgets.map((w) => (w.id === updated.id ? updated : w)),
            }
          : prev
      );
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not update widget.");
    }
  };

  const handleMoveWidget = async (idx: number, delta: -1 | 1) => {
    if (!detail) return;
    const targetIdx = idx + delta;
    if (targetIdx < 0 || targetIdx >= detail.widgets.length) return;
    const copy = [...detail.widgets];
    const [moved] = copy.splice(idx, 1);
    copy.splice(targetIdx, 0, moved);
    try {
      const updated = await reorderDashboardWidgets(
        detail.id,
        copy.map((w) => w.id)
      );
      setDetail(updated);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Reorder failed.");
    }
  };

  const handleRemoveWidget = async (widgetId: string) => {
    if (!detail) return;
    try {
      await removeDashboardWidget(detail.id, widgetId);
      setDetail((prev) =>
        prev
          ? { ...prev, widgets: prev.widgets.filter((w) => w.id !== widgetId) }
          : prev
      );
      notify("Widget removed.", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Remove failed.");
    }
  };

  const handleExportDashboardJson = () => {
    if (!detail) return;
    const blob = new Blob([JSON.stringify(detail, null, 2)], {
      type: "application/json;charset=utf-8;",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${detail.name.replace(/\s+/g, "_").toLowerCase()}.json`;
    a.click();
    URL.revokeObjectURL(url);
    notify("Exported dashboard snapshot.", "success");
  };

  if (loading) {
    return (
      <PageContainer>
        <LoadingState label="Loading BI dashboards..." />
      </PageContainer>
    );
  }

  if (error) {
    return (
      <PageContainer>
        <ErrorState
          title="Could not load dashboard"
          message={error}
          onRetry={() =>
            dashboardId ? void loadDetailView(dashboardId) : void loadList()
          }
        />
      </PageContainer>
    );
  }

  // Detail / Editor canvas view
  if (dashboardId && detail) {
    return (
      <PageContainer>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <Button variant="ghost" size="sm" onClick={() => navigate("/dashboards")}>
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            <span>All Dashboards</span>
          </Button>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => void handleToggleShare()}>
              {detail.is_shared ? (
                <>
                  <Globe className="h-3.5 w-3.5 text-primary" />
                  <span>Workspace Shared</span>
                </>
              ) : (
                <>
                  <Lock className="h-3.5 w-3.5" />
                  <span>Private</span>
                </>
              )}
            </Button>
            <Button variant="outline" size="sm" onClick={handleExportDashboardJson}>
              <Download className="h-3.5 w-3.5" />
              <span>Export</span>
            </Button>
            <Button
              size="sm"
              onClick={() => setShowAddWidget((prev) => !prev)}
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Add Widget</span>
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void handleDeleteDashboard(detail.id)}
            >
              <Trash2 className="h-3.5 w-3.5 text-danger" />
              <span>Delete</span>
            </Button>
          </div>
        </div>

        {/* Title & Inline Rename */}
        <div className="mb-5 flex flex-wrap items-center gap-3">
          {renaming ? (
            <div className="flex items-center gap-2">
              <Input
                aria-label="Dashboard title"
                value={renameText}
                onChange={(e) => setRenameText(e.target.value)}
                className="w-64"
              />
              <Button size="sm" onClick={() => void handleRenameDashboard()}>
                Save
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setRenaming(false);
                  setRenameText(detail.name);
                }}
              >
                Cancel
              </Button>
            </div>
          ) : (
            <>
              <h1 className="text-h1 font-semibold text-text">{detail.name}</h1>
              <Button
                variant="ghost"
                size="sm"
                aria-label="Rename dashboard"
                onClick={() => setRenaming(true)}
              >
                <Edit3 className="h-3.5 w-3.5" />
              </Button>
            </>
          )}
        </div>

        {/* Date Filter & Live Execution Bar */}
        <div className="mb-6 flex flex-wrap items-end justify-between gap-3 rounded-lg border border-border bg-surface p-4">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label
                htmlFor="dash-date-from"
                className="mb-1 flex items-center gap-1 text-caption text-text-muted"
              >
                <Calendar className="h-3 w-3" />
                <span>From Date</span>
              </label>
              <Input
                id="dash-date-from"
                type="date"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
                className="h-9 w-40"
              />
            </div>
            <div>
              <label
                htmlFor="dash-date-to"
                className="mb-1 block text-caption text-text-muted"
              >
                To Date
              </label>
              <Input
                id="dash-date-to"
                type="date"
                value={dateTo}
                onChange={(e) => setDateTo(e.target.value)}
                className="h-9 w-40"
              />
            </div>
            {dateFrom || dateTo ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  setDateFrom("");
                  setDateTo("");
                }}
              >
                Clear Dates
              </Button>
            ) : null}
          </div>
          <Button
            size="sm"
            disabled={executing}
            onClick={() => void handleExecuteLive()}
          >
            <RefreshCw className={cn("h-3.5 w-3.5", executing && "animate-spin")} />
            <span>{executing ? "Executing..." : "Refresh Live Data"}</span>
          </Button>
        </div>

        {/* Add Widget Panel */}
        {showAddWidget ? (
          <form
            onSubmit={(e) => void handleAddWidget(e)}
            className="mb-6 rounded-lg border border-border bg-surface p-5 space-y-4"
          >
            <h2 className="text-h3 font-semibold text-text">Add Dashboard Widget</h2>
            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <label
                  htmlFor="widget-title"
                  className="mb-1 block text-caption text-text-muted"
                >
                  Widget Title
                </label>
                <Input
                  id="widget-title"
                  value={wTitle}
                  onChange={(e) => setWTitle(e.target.value)}
                  placeholder="Monthly Net Revenue"
                  required
                />
              </div>
              <div>
                <label
                  htmlFor="widget-type"
                  className="mb-1 block text-caption text-text-muted"
                >
                  Visualization Type
                </label>
                <select
                  id="widget-type"
                  value={wType}
                  onChange={(e) => setWType(e.target.value as WidgetType)}
                  className="h-10 w-full rounded-md border border-border bg-bg px-3 text-small text-text"
                >
                  {WIDGET_TYPES.map((t) => (
                    <option key={t} value={t}>
                      {t.toUpperCase()}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label
                  htmlFor="widget-width"
                  className="mb-1 block text-caption text-text-muted"
                >
                  Canvas Width
                </label>
                <select
                  id="widget-width"
                  value={wWidth}
                  onChange={(e) => setWWidth(Number(e.target.value))}
                  className="h-10 w-full rounded-md border border-border bg-bg px-3 text-small text-text"
                >
                  <option value={4}>Compact (1/3 width)</option>
                  <option value={6}>Standard (1/2 width)</option>
                  <option value={12}>Full Width</option>
                </select>
              </div>
            </div>

            {savedQueries.length > 0 ? (
              <div>
                <label
                  htmlFor="widget-saved-query"
                  className="mb-1 block text-caption text-text-muted"
                >
                  Reusable Saved Query (optional)
                </label>
                <select
                  id="widget-saved-query"
                  value={wSavedId}
                  onChange={(e) => setWSavedId(e.target.value)}
                  className="h-10 w-full rounded-md border border-border bg-bg px-3 text-small text-text"
                >
                  <option value="">Write custom validated SQL below</option>
                  {savedQueries.map((sq) => (
                    <option key={sq.id} value={sq.id}>
                      {sq.name}
                    </option>
                  ))}
                </select>
              </div>
            ) : null}

            {!wSavedId ? (
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="widget-source"
                    className="mb-1 block text-caption text-text-muted"
                  >
                    Data Source
                  </label>
                  <select
                    id="widget-source"
                    value={wSourceId}
                    onChange={(e) => setWSourceId(e.target.value)}
                    className="h-10 w-full rounded-md border border-border bg-bg px-3 text-small text-text"
                    required
                  >
                    <option value="">Select data source...</option>
                    {sources.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} ({s.dialect})
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label
                    htmlFor="widget-date-col"
                    className="mb-1 block text-caption text-text-muted"
                  >
                    Date Filter Column (optional)
                  </label>
                  <Input
                    id="widget-date-col"
                    value={wDateCol}
                    onChange={(e) => setWDateCol(e.target.value)}
                    placeholder="ord_dt or order_date"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label
                    htmlFor="widget-sql"
                    className="mb-1 block text-caption text-text-muted"
                  >
                    Read-Only SQL Query
                  </label>
                  <textarea
                    id="widget-sql"
                    rows={3}
                    value={wSql}
                    onChange={(e) => setWSql(e.target.value)}
                    placeholder="SELECT region, SUM(tot_amt) AS total FROM ord_hdr GROUP BY region"
                    className="w-full rounded-md border border-border bg-bg p-2.5 font-mono text-caption text-text"
                    required
                  />
                </div>
              </div>
            ) : null}

            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="ghost"
                onClick={() => setShowAddWidget(false)}
              >
                Cancel
              </Button>
              <Button type="submit" disabled={addingWidget}>
                {addingWidget ? "Validating & Adding..." : "Create Widget"}
              </Button>
            </div>
          </form>
        ) : null}

        {/* Widget Grid Canvas */}
        {detail.widgets.length === 0 ? (
          <EmptyState
            title="No widgets on this dashboard yet"
            description="Add a widget above or save any verified chart directly from Ask TrustSQL."
          />
        ) : (
          <div className="grid grid-cols-12 gap-4">
            {detail.widgets.map((w, idx) => {
              const spanClass =
                w.width_cols >= 12
                  ? "col-span-12"
                  : w.width_cols <= 4
                    ? "col-span-12 md:col-span-4"
                    : "col-span-12 md:col-span-6";
              return (
                <div
                  key={w.id}
                  className={cn(
                    spanClass,
                    "flex flex-col justify-between rounded-lg border border-border bg-surface p-4 space-y-3"
                  )}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-lead font-semibold text-text">{w.title}</h3>
                      <p className="font-mono text-[11px] text-text-muted truncate max-w-md">
                        {w.sql}
                      </p>
                    </div>
                    <div className="flex items-center gap-1">
                      <select
                        aria-label={`Chart type for ${w.title}`}
                        value={w.widget_type}
                        onChange={(e) =>
                          void handleChangeWidgetType(w, e.target.value as WidgetType)
                        }
                        className="h-7 rounded border border-border bg-bg px-1.5 text-caption text-text"
                      >
                        {WIDGET_TYPES.map((t) => (
                          <option key={t} value={t}>
                            {t.toUpperCase()}
                          </option>
                        ))}
                      </select>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7"
                        disabled={idx === 0}
                        aria-label="Move widget earlier"
                        onClick={() => void handleMoveWidget(idx, -1)}
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7"
                        disabled={idx === detail.widgets.length - 1}
                        aria-label="Move widget later"
                        onClick={() => void handleMoveWidget(idx, 1)}
                      >
                        <ArrowDown className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7"
                        aria-label={`Remove ${w.title}`}
                        onClick={() => void handleRemoveWidget(w.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5 text-danger" />
                      </Button>
                    </div>
                  </div>

                  <WidgetVisual widget={w} />
                </div>
              );
            })}
          </div>
        )}
      </PageContainer>
    );
  }

  // Dashboard listing view
  return (
    <PageContainer>
      <PageHeading
        title="BI Dashboards"
        description="Build, share, and monitor live read-only business intelligence dashboards backed by validated SQL."
      />

      <form
        onSubmit={(e) => void handleCreateDashboard(e)}
        className="mb-6 rounded-lg border border-border bg-surface p-5 space-y-3"
      >
        <h2 className="flex items-center gap-2 text-h3 font-semibold text-text">
          <Plus className="h-4 w-4 text-primary" aria-hidden="true" />
          <span>Create New Dashboard</span>
        </h2>
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[220px] flex-1">
            <label
              htmlFor="new-dash-name"
              className="mb-1 block text-caption text-text-muted"
            >
              Dashboard Name
            </label>
            <Input
              id="new-dash-name"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Executive Revenue & Operations"
              required
            />
          </div>
          <div className="min-w-[240px] flex-1">
            <label
              htmlFor="new-dash-desc"
              className="mb-1 block text-caption text-text-muted"
            >
              Description (optional)
            </label>
            <Input
              id="new-dash-desc"
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              placeholder="Key sales, regional trends, and payment breakdowns"
            />
          </div>
          <Button type="submit" disabled={creating}>
            {creating ? "Creating..." : "Create Dashboard"}
          </Button>
        </div>
      </form>

      {list.length === 0 ? (
        <EmptyState
          title="No dashboards created yet"
          description="Create your first BI dashboard above or click 'Save to Dashboard' on any verified answer in Ask TrustSQL."
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {list.map((d) => (
            <div
              key={d.id}
              className="flex flex-col justify-between rounded-lg border border-border bg-surface p-5 transition-colors hover:border-primary/40"
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <span className="flex items-center gap-2 text-lead font-semibold text-text">
                    <LayoutGrid className="h-4 w-4 text-primary" />
                    <span>{d.name}</span>
                  </span>
                  <Badge variant={d.is_shared ? "info" : "neutral"}>
                    {d.is_shared ? "Shared" : "Private"}
                  </Badge>
                </div>
                {d.description ? (
                  <p className="mt-1.5 text-caption text-text-muted">
                    {d.description}
                  </p>
                ) : null}
              </div>

              <div className="mt-4 flex items-center justify-between border-t border-border pt-3">
                <span className="text-caption tabular-nums text-text-muted">
                  {d.widget_count} widget(s)
                </span>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => navigate(`/dashboards/${d.id}`)}
                  >
                    Open
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={`Delete ${d.name}`}
                    onClick={() => void handleDeleteDashboard(d.id)}
                  >
                    <Trash2 className="h-3.5 w-3.5 text-danger" />
                  </Button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </PageContainer>
  );
}
