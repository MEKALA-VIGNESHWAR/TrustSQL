import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  BarChart3,
  CheckCircle2,
  Edit3,
  GitBranch,
  RefreshCw,
  Search,
  Table2,
  Trash2,
  Upload,
} from "lucide-react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  confirmZipRelationships,
  deleteDataset,
  getDatasetDetail,
  getDatasetPreview,
  refreshDatasetAnalytics,
  renameDatasetTable,
  reuploadDataset,
  type DatasetAnalytics,
  type DatasetDetailResponse,
  type DatasetPreviewResponse,
  type DatasetTableProfile,
  type DetectedRelationship,
} from "@/api/uploads";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { ErrorState, LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function corrColor(val: number): string {
  if (val >= 0.7) return "bg-primary/25 text-text";
  if (val >= 0.3) return "bg-primary/10 text-text";
  if (val <= -0.7) return "bg-danger/25 text-text";
  if (val <= -0.3) return "bg-danger/10 text-text";
  return "bg-surface text-text-muted";
}

export function DatasetDetailsPage() {
  const { datasetId } = useParams<{ datasetId: string }>();
  const navigate = useNavigate();
  const { notify } = useToast();

  const [detail, setDetail] = useState<DatasetDetailResponse | null>(null);
  const [analytics, setAnalytics] = useState<DatasetAnalytics | null>(null);
  const [preview, setPreview] = useState<DatasetPreviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [activeTable, setActiveTable] = useState("");
  const [tables, setTables] = useState<DatasetTableProfile[]>([]);
  const [relationships, setRelationships] = useState<DetectedRelationship[]>([]);
  const [renamingTable, setRenamingTable] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [savingRename, setSavingRename] = useState(false);
  const [savingRels, setSavingRels] = useState(false);
  const [reuploading, setReuploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadDetail = useCallback(async () => {
    if (!datasetId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await getDatasetDetail(datasetId);
      setDetail(data);
      setAnalytics(data.analytics);
      setPreview(data.preview);
      const tbls = data.tables ?? [];
      setTables(tbls);
      if (tbls.length > 0) {
        setActiveTable((prev) =>
          prev && tbls.some((t) => t.name === prev) ? prev : tbls[0].name
        );
      }
      setRelationships(
        (data.relationships ?? []).map((r) => ({
          ...r,
          confirmed: r.confirmed ?? true,
        }))
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dataset.");
    } finally {
      setLoading(false);
    }
  }, [datasetId]);

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  const handleRefreshAnalytics = async () => {
    if (!datasetId) return;
    setRefreshing(true);
    try {
      const updated = await refreshDatasetAnalytics(datasetId);
      setAnalytics(updated);
      notify("Dataset analytics refreshed.", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to refresh analytics.");
    } finally {
      setRefreshing(false);
    }
  };

  const handlePreviewPage = async (
    nextPage: number,
    nextSearch: string,
    targetTable = activeTable
  ) => {
    if (!datasetId) return;
    setPreviewLoading(true);
    try {
      const res = await getDatasetPreview(
        datasetId,
        nextSearch,
        nextPage,
        25,
        targetTable
      );
      setPreview(res);
      setPage(nextPage);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load preview.");
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleSelectTable = async (tblName: string) => {
    setActiveTable(tblName);
    await handlePreviewPage(1, search, tblName);
  };

  const handleRenameSubmit = async () => {
    if (!datasetId || !renamingTable || !renameValue.trim()) return;
    setSavingRename(true);
    try {
      const updated = await renameDatasetTable(
        datasetId,
        renamingTable,
        renameValue.trim()
      );
      setDetail(updated);
      setTables(updated.tables ?? []);
      setRelationships(
        (updated.relationships ?? []).map((r) => ({ ...r, confirmed: true }))
      );
      const nextTbl = updated.tables?.[0]?.name ?? "";
      setActiveTable(nextTbl);
      setRenamingTable(null);
      setRenameValue("");
      notify("Table renamed and schema refreshed.", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Rename failed.");
    } finally {
      setSavingRename(false);
    }
  };

  const handleSaveRelationships = async () => {
    if (!datasetId) return;
    setSavingRels(true);
    try {
      const saved = await confirmZipRelationships(datasetId, relationships);
      setRelationships(saved.map((r) => ({ ...r, confirmed: true })));
      notify("Confirmed relationships saved.", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to update relationships.");
    } finally {
      setSavingRels(false);
    }
  };

  const handleReuploadFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!datasetId || !file) return;
    setReuploading(true);
    try {
      await reuploadDataset(datasetId, file);
      await loadDetail();
      notify(`Updated dataset with ${file.name}.`, "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Re-upload failed.");
    } finally {
      setReuploading(false);
    }
  };

  const handleDelete = async () => {
    if (!datasetId) return;
    try {
      await deleteDataset(datasetId);
      notify("Dataset deleted.", "success");
      navigate("/sources");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Delete failed.");
    }
  };

  if (loading) {
    return (
      <PageContainer>
        <LoadingState label="Analyzing dataset and computing statistics..." />
      </PageContainer>
    );
  }

  if (error || !detail) {
    return (
      <PageContainer>
        <ErrorState
          title="Could not load dataset analytics"
          message={error || "Dataset not found."}
          onRetry={() => void loadDetail()}
        />
      </PageContainer>
    );
  }

  const totalPages = preview ? Math.max(1, Math.ceil(preview.total_rows / preview.page_size)) : 1;

  return (
    <PageContainer>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <Button variant="ghost" size="sm" onClick={() => navigate("/sources")}>
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          <span>Back to Data Sources</span>
        </Button>
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileInputRef}
            type="file"
            accept=".csv,.xlsx,.json,.zip"
            className="hidden"
            onChange={(e) => void handleReuploadFile(e)}
          />
          <Button
            variant="outline"
            size="sm"
            disabled={reuploading}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload className="h-3.5 w-3.5" />
            <span>{reuploading ? "Updating..." : "Re-upload Updated File"}</span>
          </Button>
          {detail.dataset.file_type !== "zip" ? (
            <Button
              variant="outline"
              size="sm"
              disabled={refreshing}
              onClick={() => void handleRefreshAnalytics()}
            >
              <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
              <span>{refreshing ? "Refreshing..." : "Refresh Analytics"}</span>
            </Button>
          ) : null}
          <Button variant="outline" size="sm" onClick={() => void handleDelete()}>
            <Trash2 className="h-3.5 w-3.5 text-danger" />
            <span>Delete</span>
          </Button>
        </div>
      </div>

      <PageHeading
        title={detail.dataset.original_filename}
        description={`Dataset ID: ${detail.dataset.id} · Status: ${detail.dataset.status}`}
      />

      {detail.dataset.profile &&
      ((detail.dataset.profile.warnings?.length ?? 0) > 0 ||
        detail.dataset.profile.detected_encoding) ? (
        <div className="mb-6 rounded-lg border border-border bg-surface p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-2 text-small font-semibold text-text">
              <AlertTriangle className="h-4 w-4 text-warning" aria-hidden="true" />
              <span>Ingestion Diagnostics &amp; Quality Checks</span>
            </span>
            <div className="flex items-center gap-2">
              {detail.dataset.profile.detected_encoding ? (
                <Badge variant="neutral">
                  Encoding: {detail.dataset.profile.detected_encoding}
                </Badge>
              ) : null}
              {detail.dataset.profile.detected_delimiter ? (
                <Badge variant="neutral">
                  Delimiter: &quot;{detail.dataset.profile.detected_delimiter}&quot;
                </Badge>
              ) : null}
            </div>
          </div>
          {detail.dataset.profile.warnings &&
          detail.dataset.profile.warnings.length > 0 ? (
            <ul className="list-disc pl-5 text-caption text-text-muted space-y-1">
              {detail.dataset.profile.warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {tables.length > 0 ? (
        <div className="mb-6 rounded-lg border border-border bg-surface p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="flex items-center gap-2 text-h3 font-semibold text-text">
              <Table2 className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>Staged Tables ({tables.length})</span>
            </h2>
            <div className="flex flex-wrap items-center gap-2">
              {tables.map((t) => (
                <Button
                  key={t.name}
                  size="sm"
                  variant={activeTable === t.name ? "default" : "outline"}
                  onClick={() => void handleSelectTable(t.name)}
                >
                  <span className="font-mono">{t.name}</span>
                  <span className="ml-1.5 text-caption opacity-80">
                    ({t.row_count.toLocaleString()})
                  </span>
                </Button>
              ))}
            </div>
          </div>

          {tables
            .filter((t) => !activeTable || t.name === activeTable)
            .map((tbl) => (
              <div key={tbl.name} className="space-y-3 border-t border-border pt-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-small font-semibold text-text">
                      {tbl.name}
                    </span>
                    <Badge variant="neutral">
                      {tbl.row_count.toLocaleString()} rows
                    </Badge>
                    <Badge variant="neutral">{tbl.columns.length} columns</Badge>
                  </div>
                  {renamingTable === tbl.name ? (
                    <div className="flex items-center gap-2">
                      <Input
                        aria-label="New table name"
                        value={renameValue}
                        onChange={(e) => setRenameValue(e.target.value)}
                        placeholder="new_table_name"
                        className="h-8 w-44 font-mono text-caption"
                      />
                      <Button
                        size="sm"
                        disabled={savingRename}
                        onClick={() => void handleRenameSubmit()}
                      >
                        Save
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                          setRenamingTable(null);
                          setRenameValue("");
                        }}
                      >
                        Cancel
                      </Button>
                    </div>
                  ) : (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setRenamingTable(tbl.name);
                        setRenameValue(tbl.name);
                      }}
                    >
                      <Edit3 className="h-3.5 w-3.5" />
                      <span>Rename Table</span>
                    </Button>
                  )}
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-caption">
                    <thead className="border-b border-border text-text-muted">
                      <tr>
                        <th className="py-1.5 pr-4">Column</th>
                        <th className="py-1.5 pr-4">Type</th>
                        <th className="py-1.5 pr-4">Role</th>
                        <th className="py-1.5 pr-4">Null %</th>
                        <th className="py-1.5 pr-4">Unique %</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {tbl.columns.map((c) => (
                        <tr key={c.name}>
                          <td className="py-1.5 pr-4 font-mono text-text">{c.name}</td>
                          <td className="py-1.5 pr-4 text-text-muted">{c.data_type}</td>
                          <td className="py-1.5 pr-4 text-text-muted">
                            {c.is_primary_key ? "primary_key" : c.column_role || "column"}
                          </td>
                          <td className="py-1.5 pr-4 tabular-nums text-text">
                            {c.null_pct}%
                          </td>
                          <td className="py-1.5 pr-4 tabular-nums text-text">
                            {c.unique_pct}%
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
        </div>
      ) : null}

      {relationships.length > 0 ? (
        <div className="mb-6 rounded-lg border border-border bg-surface p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-h3 font-semibold text-text">
              <GitBranch className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>Detected &amp; Confirmed Relationships</span>
            </h2>
            <Button
              size="sm"
              disabled={savingRels}
              onClick={() => void handleSaveRelationships()}
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              <span>{savingRels ? "Saving..." : "Save Relationships"}</span>
            </Button>
          </div>
          <div className="space-y-2">
            {relationships.map((rel, idx) => {
              const originLabel =
                rel.origin === "enforced"
                  ? "Database-enforced"
                  : rel.origin === "user_confirmed"
                    ? "User-confirmed"
                    : "Inferred";
              const badgeVariant =
                rel.origin === "enforced" || rel.origin === "user_confirmed"
                  ? "success"
                  : "warning";
              return (
                <label
                  key={`${rel.from_table}.${rel.from_column}->${rel.to_table}.${rel.to_column}`}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-background px-3 py-2 text-caption"
                >
                  <div className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={rel.confirmed !== false}
                      onChange={() =>
                        setRelationships((prev) =>
                          prev.map((item, i) =>
                            i === idx
                              ? { ...item, confirmed: item.confirmed === false }
                              : item
                          )
                        )
                      }
                    />
                    <span className="font-mono text-text">
                      {rel.from_table}.{rel.from_column} &rarr; {rel.to_table}.
                      {rel.to_column}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant={badgeVariant}>{originLabel}</Badge>
                    <span className="tabular-nums text-text-muted">
                      {Math.round(rel.confidence * 100)}% overlap
                    </span>
                  </div>
                </label>
              );
            })}
          </div>
        </div>
      ) : null}

      {analytics ? (
        <div className="space-y-6">
          {/* Overview Metrics */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div className="rounded-lg border border-border bg-surface p-4">
              <div className="text-caption text-text-muted">File Size</div>
              <div className="mt-1 text-h3 font-semibold tabular-nums text-text">
                {formatBytes(analytics.file_size_bytes)}
              </div>
            </div>
            <div className="rounded-lg border border-border bg-surface p-4">
              <div className="text-caption text-text-muted">Total Rows</div>
              <div className="mt-1 text-h3 font-semibold tabular-nums text-text">
                {analytics.row_count.toLocaleString()}
              </div>
            </div>
            <div className="rounded-lg border border-border bg-surface p-4">
              <div className="text-caption text-text-muted">Total Columns</div>
              <div className="mt-1 text-h3 font-semibold tabular-nums text-text">
                {analytics.column_count}
              </div>
            </div>
            <div className="rounded-lg border border-border bg-surface p-4">
              <div className="text-caption text-text-muted">Duplicate Rows</div>
              <div className="mt-1 text-h3 font-semibold tabular-nums text-text">
                {analytics.duplicate_rows.toLocaleString()}
              </div>
            </div>
            <div className="rounded-lg border border-border bg-surface p-4">
              <div className="text-caption text-text-muted">Missing Cells</div>
              <div className="mt-1 text-h3 font-semibold tabular-nums text-text">
                {analytics.total_null_cells.toLocaleString()}
              </div>
            </div>
          </div>

          {/* Column Overview Table */}
          <div className="rounded-lg border border-border bg-surface p-5">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-h3 font-semibold text-text">Column Summary</h2>
              {analytics.chunked_streaming ? (
                <Badge variant="info">Streamed (Large CSV)</Badge>
              ) : null}
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-small">
                <thead className="border-b border-border text-caption text-text-muted">
                  <tr>
                    <th className="py-2 pr-4">Column</th>
                    <th className="py-2 pr-4">Type</th>
                    <th className="py-2 pr-4">Missing / Nulls</th>
                    <th className="py-2 pr-4">Unique Values</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {analytics.columns.map((col) => (
                    <tr key={col.name}>
                      <td className="py-2 pr-4 font-mono text-caption text-text">{col.name}</td>
                      <td className="py-2 pr-4 text-caption text-text-muted">{col.data_type}</td>
                      <td className="py-2 pr-4 tabular-nums text-caption text-text">
                        {col.null_count} ({col.null_pct}%)
                      </td>
                      <td className="py-2 pr-4 tabular-nums text-caption text-text">
                        {col.unique_count} ({col.unique_pct}%)
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Numerical Statistics & Histograms */}
          {analytics.numeric_stats.length > 0 ? (
            <div className="space-y-4">
              <h2 className="flex items-center gap-2 text-h3 font-semibold text-text">
                <BarChart3 className="h-4 w-4 text-primary" aria-hidden="true" />
                <span>Numerical Analytics &amp; Distributions</span>
              </h2>
              <div className="grid gap-4 md:grid-cols-2">
                {analytics.numeric_stats.map((num) => (
                  <div
                    key={num.column}
                    className="rounded-lg border border-border bg-surface p-4 space-y-3"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-small font-semibold text-text">
                        {num.column}
                      </span>
                      <Badge variant={num.outlier_count > 0 ? "warning" : "neutral"}>
                        {num.outlier_count} outlier(s)
                      </Badge>
                    </div>
                    <div className="grid grid-cols-3 gap-2 text-caption">
                      <div>
                        <span className="text-text-muted">Min:</span>{" "}
                        <span className="font-mono text-text">{num.min ?? "—"}</span>
                      </div>
                      <div>
                        <span className="text-text-muted">Max:</span>{" "}
                        <span className="font-mono text-text">{num.max ?? "—"}</span>
                      </div>
                      <div>
                        <span className="text-text-muted">Mean:</span>{" "}
                        <span className="font-mono text-text">{num.mean ?? "—"}</span>
                      </div>
                      <div>
                        <span className="text-text-muted">Median:</span>{" "}
                        <span className="font-mono text-text">{num.median ?? "—"}</span>
                      </div>
                      <div>
                        <span className="text-text-muted">Std Dev:</span>{" "}
                        <span className="font-mono text-text">{num.std ?? "—"}</span>
                      </div>
                      <div>
                        <span className="text-text-muted">Count:</span>{" "}
                        <span className="font-mono text-text">{num.count}</span>
                      </div>
                    </div>
                    {num.histogram.length > 0 ? (
                      <div className="h-44 w-full">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart data={num.histogram}>
                            <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                            <XAxis dataKey="label" tick={{ fontSize: 10 }} />
                            <YAxis tick={{ fontSize: 10 }} />
                            <Tooltip />
                            <Bar dataKey="count" fill="var(--primary)" radius={[4, 4, 0, 0]} />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {/* Categorical Analytics & Bar Charts */}
          {analytics.categorical_stats.length > 0 ? (
            <div className="space-y-4">
              <h2 className="text-h3 font-semibold text-text">Categorical Analytics</h2>
              <div className="grid gap-4 md:grid-cols-2">
                {analytics.categorical_stats.map((cat) => (
                  <div
                    key={cat.column}
                    className="rounded-lg border border-border bg-surface p-4 space-y-3"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-small font-semibold text-text">
                        {cat.column}
                      </span>
                      <Badge variant="neutral">{cat.unique_count} unique</Badge>
                    </div>
                    {cat.top_values.length > 0 ? (
                      <>
                        <div className="h-44 w-full">
                          <ResponsiveContainer width="100%" height="100%">
                            <BarChart data={cat.top_values}>
                              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                              <XAxis dataKey="value" tick={{ fontSize: 10 }} />
                              <YAxis tick={{ fontSize: 10 }} />
                              <Tooltip />
                              <Bar dataKey="count" fill="var(--primary)" radius={[4, 4, 0, 0]} />
                            </BarChart>
                          </ResponsiveContainer>
                        </div>
                        <ul className="space-y-1 text-caption">
                          {cat.top_values.slice(0, 5).map((tv) => (
                            <li key={tv.value} className="flex justify-between">
                              <span className="truncate text-text">{tv.value}</span>
                              <span className="font-mono tabular-nums text-text-muted">
                                {tv.count} ({tv.pct}%)
                              </span>
                            </li>
                          ))}
                        </ul>
                      </>
                    ) : null}
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {/* Correlation Heatmap */}
          {analytics.correlation && analytics.correlation.columns.length >= 2 ? (
            <div className="rounded-lg border border-border bg-surface p-5">
              <h2 className="mb-3 text-h3 font-semibold text-text">
                Correlation Heatmap (Pearson)
              </h2>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-center text-caption">
                  <thead>
                    <tr>
                      <th className="p-2 text-left text-text-muted">Column</th>
                      {analytics.correlation.columns.map((c) => (
                        <th key={c} className="p-2 font-mono text-text">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {analytics.correlation.columns.map((rowCol, i) => (
                      <tr key={rowCol}>
                        <td className="p-2 text-left font-mono text-text">{rowCol}</td>
                        {analytics.correlation!.matrix[i].map((val, j) => (
                          <td
                            key={`${rowCol}-${j}`}
                            className={cn("border border-border p-2 font-mono tabular-nums", corrColor(val))}
                          >
                            {val.toFixed(2)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Searchable, Paginated Data Preview */}
      {preview ? (
        <div className="mt-6 rounded-lg border border-border bg-surface p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-h3 font-semibold text-text">Data Preview</h2>
              <p className="text-caption text-text-muted">
                Showing {preview.rows.length} of {preview.total_rows.toLocaleString()} matching row(s)
              </p>
            </div>
            <form
              className="flex items-center gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                void handlePreviewPage(1, search);
              }}
            >
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-text-muted" />
                <Input
                  aria-label="Search dataset preview"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search rows..."
                  className="pl-8"
                />
              </div>
              <Button type="submit" variant="outline" size="sm" disabled={previewLoading}>
                Search
              </Button>
            </form>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-caption">
              <thead className="border-b border-border text-text-muted">
                <tr>
                  {preview.columns.map((c) => (
                    <th key={c} className="whitespace-nowrap py-2 pr-4 font-mono">
                      {c}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {preview.rows.map((row, idx) => (
                  <tr key={idx}>
                    {preview.columns.map((c) => (
                      <td key={c} className="whitespace-nowrap py-2 pr-4 text-text">
                        {row[c] === null || row[c] === undefined ? "NULL" : String(row[c])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between border-t border-border pt-3 text-caption">
            <span className="text-text-muted">
              Page {page} of {totalPages}
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1 || previewLoading}
                onClick={() => void handlePreviewPage(page - 1, search)}
              >
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= totalPages || previewLoading}
                onClick={() => void handlePreviewPage(page + 1, search)}
              >
                Next
              </Button>
            </div>
          </div>
        </div>
      ) : null}
    </PageContainer>
  );
}
