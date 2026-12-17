import { useEffect, useState, useTransition } from "react";
import {
  BookOpen,
  CheckCircle2,
  GitCompare,
  Play,
  Sparkles,
} from "lucide-react";
import {
  isMockModeEnabled,
  listWorkspaceSources,
  type WorkspaceSourceSummary,
} from "@/api/ask";
import {
  bootstrapSemanticDraft,
  saveSemanticLayer,
  testSemanticMetric,
  useSemanticLayer,
} from "@/api/semantic";
import type {
  MetricTestResult,
  SemanticLayerResponse,
  SemanticMetric,
} from "@/api/types";
import { EmptyState } from "@/components/EmptyState";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Textarea } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { formatDateTime, formatDurationMs } from "@/lib/format";
import { cn } from "@/lib/utils";

type SemanticTab = "metrics" | "dimensions" | "relationships" | "glossary";

export function SemanticLayerPage() {
  const { notify } = useToast();
  const [sources, setSources] = useState<WorkspaceSourceSummary[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState("demo_shop");

  useEffect(() => {
    if (isMockModeEnabled()) return;
    void listWorkspaceSources().then((items) => {
      setSources(items);
      if (items.length > 0) {
        setSelectedSourceId((prev) =>
          items.some((s) => s.id === prev) ? prev : items[0].id
        );
      }
    });
  }, []);

  const semanticQuery = useSemanticLayer(selectedSourceId);

  const [tab, setTab] = useState<SemanticTab>("metrics");
  const [, startTransition] = useTransition();
  const [layer, setLayer] = useState<SemanticLayerResponse | null>(null);
  const [selectedMetricId, setSelectedMetricId] = useState<string>("");

  // Metric editor state
  const [editName, setEditName] = useState("");
  const [editDesc, setEditDesc] = useState("");
  const [editSynonyms, setEditSynonyms] = useState("");
  const [editSql, setEditSql] = useState("");
  const [editFilters, setEditFilters] = useState("");

  const [testResult, setTestResult] = useState<MetricTestResult | null>(null);
  const [isTesting, setIsTesting] = useState(false);
  const [showDiff, setShowDiff] = useState(false);

  useEffect(() => {
    if (semanticQuery.data) {
      setLayer(semanticQuery.data);
      if (semanticQuery.data.metrics.length > 0 && !selectedMetricId) {
        setSelectedMetricId(semanticQuery.data.metrics[0].id);
      }
    }
  }, [semanticQuery.data, selectedMetricId]);

  const metrics = layer?.metrics ?? [];
  const activeMetric: SemanticMetric | null =
    metrics.find((m) => m.id === selectedMetricId) ?? metrics[0] ?? null;

  useEffect(() => {
    if (!activeMetric) {
      return;
    }
    setEditName(activeMetric.name);
    setEditDesc(activeMetric.description);
    setEditSynonyms(activeMetric.synonyms.join(", "));
    setEditSql(activeMetric.sql_expression);
    setEditFilters(activeMetric.filters);
    setTestResult(null);
  }, [activeMetric]);

  const handleTabChange = (next: SemanticTab) => {
    startTransition(() => {
      setTab(next);
    });
  };

  const handleRunTest = async () => {
    if (!editSql.trim()) {
      notify("Enter a SQL expression first.");
      return;
    }
    setIsTesting(true);
    try {
      const res = await testSemanticMetric(selectedSourceId, editSql, editFilters);
      setTestResult(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Metric test failed.");
    } finally {
      setIsTesting(false);
    }
  };

  const handleSaveAndApprove = async () => {
    if (!layer || !activeMetric) {
      return;
    }
    const nextNum =
      Number(activeMetric.version.replace(/[^0-9]/g, "") || "1") + 1;
    const nextVersion = `v${nextNum}`;
    const updatedMetric: SemanticMetric = {
      ...activeMetric,
      name: editName.trim() || activeMetric.name,
      description: editDesc.trim(),
      synonyms: editSynonyms
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      sql_expression: editSql.trim(),
      filters: editFilters.trim(),
      status: "approved",
      version: nextVersion,
      versions: [
        ...activeMetric.versions,
        {
          version: nextVersion,
          updated_at: new Date().toISOString(),
          updated_by: "owner",
          sql_expression: editSql.trim(),
          filters: editFilters.trim(),
          description: editDesc.trim(),
        },
      ],
    };

    const nextLayer: SemanticLayerResponse = {
      ...layer,
      metrics: layer.metrics.map((m) =>
        m.id === activeMetric.id ? updatedMetric : m
      ),
    };

    try {
      const saved = await saveSemanticLayer(selectedSourceId, nextLayer);
      setLayer(saved);
      notify(`Saved and approved ${updatedMetric.name} (${nextVersion}).`, "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to save semantic layer.");
    }
  };

  const handleBootstrap = async () => {
    const drafted = await bootstrapSemanticDraft(selectedSourceId);
    if (!drafted) {
      notify("Auto-draft failed — check that the selected source has been profiled.");
      return;
    }
    setLayer(drafted);
    notify("Auto-drafted semantic definitions loaded for review.", "success");
  };

  const approvedCount = metrics.filter((m) => m.status === "approved").length;
  const draftCount = metrics.filter((m) => m.status === "ai_draft").length;

  const prevVersion =
    activeMetric && activeMetric.versions.length >= 2
      ? activeMetric.versions[activeMetric.versions.length - 2]
      : null;
  const latestVersion =
    activeMetric && activeMetric.versions.length >= 1
      ? activeMetric.versions[activeMetric.versions.length - 1]
      : null;

  return (
    <PageContainer>
      <PageHeading
        title="Business Definitions"
        description="Define, test, and approve canonical business metrics, dimensions, join paths, and glossary terms."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {sources.length > 1 ? (
              <select
                aria-label="Select data source"
                value={selectedSourceId}
                onChange={(e) => {
                  setSelectedSourceId(e.target.value);
                  setSelectedMetricId("");
                  setLayer(null);
                }}
                className="h-8 rounded-md border border-border bg-surface px-2.5 text-caption text-text"
              >
                {sources.map((src) => (
                  <option key={src.id} value={src.id}>
                    {src.name} ({src.dialect})
                  </option>
                ))}
              </select>
            ) : null}
            {layer?.is_illustrative ? (
              <Badge variant="info">Illustrative data</Badge>
            ) : null}
            {metrics.length > 0 ? (
              <Badge variant="success">
                {approvedCount} Approved · {draftCount} Unverified
              </Badge>
            ) : null}
            <Button variant="outline" size="sm" onClick={() => void handleBootstrap()}>
              <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>Auto-draft from schema</span>
            </Button>
          </div>
        }
      />

      {semanticQuery.isLoading ? (
        <LoadingState label="Loading semantic definitions..." className="mb-4" />
      ) : null}

      <Tabs<SemanticTab>
        value={tab}
        onChange={handleTabChange}
        ariaLabel="Semantic layer sections"
        items={[
          { id: "metrics", label: "Metrics" },
          { id: "dimensions", label: "Dimensions" },
          { id: "relationships", label: "Relationships" },
          { id: "glossary", label: "Glossary" },
        ]}
      />

      {!layer ? (
        <div className="mt-4">
          <EmptyState
            icon={<BookOpen className="h-5 w-5" aria-hidden="true" />}
            title={`No ${tab} defined yet`}
            description="Semantic layer definitions, versioning, and metric testing connect in Phase 3 via /api/semantic/{connection_id}."
          />
        </div>
      ) : (
        <div className="mt-5">
          {tab === "metrics" ? (
            <div className="grid gap-6 lg:grid-cols-12">
              {/* Left: metrics list */}
              <div className="space-y-2 lg:col-span-4">
                {metrics.map((m) => {
                  const selected = activeMetric?.id === m.id;
                  return (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => setSelectedMetricId(m.id)}
                      className={cn(
                        "w-full rounded-lg border p-3.5 text-left transition-colors duration-fast focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        selected
                          ? "border-primary bg-primary-soft/50"
                          : "border-border bg-surface hover:bg-surface-2/60"
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-body font-semibold text-text">
                          {m.name}
                        </span>
                        <Badge
                          variant={
                            m.status === "approved" ? "success" : "warning"
                          }
                        >
                          {m.status === "approved"
                            ? `Approved ${m.version}`
                            : "AI-draft"}
                        </Badge>
                      </div>
                      <p className="mt-1 line-clamp-2 text-caption text-text-muted">
                        {m.description}
                      </p>
                    </button>
                  );
                })}
              </div>

              {/* Right: Metric editor + live test + version diff */}
              {activeMetric ? (
                <div className="space-y-4 rounded-lg border border-border bg-surface p-5 lg:col-span-8">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
                    <div>
                      <h2 className="text-h3 font-semibold text-text">
                        {activeMetric.name}
                      </h2>
                      <p className="text-caption text-text-muted">
                        Version {activeMetric.version} ·{" "}
                        {activeMetric.status === "approved"
                          ? "User-confirmed"
                          : "AI-drafted (needs approval)"}
                      </p>
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setShowDiff((prev) => !prev)}
                    >
                      <GitCompare className="h-4 w-4" aria-hidden="true" />
                      <span>Version diff ({activeMetric.versions.length})</span>
                    </Button>
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <label htmlFor="metric-name" className="text-caption font-medium text-text-muted">
                        Metric Name
                      </label>
                      <Input
                        id="metric-name"
                        value={editName}
                        onChange={(e) => setEditName(e.target.value)}
                      />
                    </div>
                    <div className="space-y-1.5">
                      <label htmlFor="metric-synonyms" className="text-caption font-medium text-text-muted">
                        Synonyms (comma-separated)
                      </label>
                      <Input
                        id="metric-synonyms"
                        value={editSynonyms}
                        onChange={(e) => setEditSynonyms(e.target.value)}
                      />
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label htmlFor="metric-desc" className="text-caption font-medium text-text-muted">
                      Description
                    </label>
                    <Input
                      id="metric-desc"
                      value={editDesc}
                      onChange={(e) => setEditDesc(e.target.value)}
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label htmlFor="metric-sql" className="text-caption font-medium text-text-muted">
                      SQL Expression
                    </label>
                    <Textarea
                      id="metric-sql"
                      value={editSql}
                      onChange={(e) => setEditSql(e.target.value)}
                      className="min-h-[72px] font-mono text-caption"
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label htmlFor="metric-filters" className="text-caption font-medium text-text-muted">
                      Required Filters
                    </label>
                    <Input
                      id="metric-filters"
                      value={editFilters}
                      onChange={(e) => setEditFilters(e.target.value)}
                      className="font-mono text-caption"
                    />
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={isTesting}
                      onClick={() => void handleRunTest()}
                    >
                      <Play className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{isTesting ? "Running..." : "Test metric"}</span>
                    </Button>
                    <Button type="button" size="sm" onClick={() => void handleSaveAndApprove()}>
                      <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                      <span>Approve &amp; Save</span>
                    </Button>
                  </div>

                  {testResult ? (
                    <div
                      role="status"
                      className="rounded-md border border-success/30 bg-success-soft/50 p-3.5 text-small"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-text">
                          Sample result:{" "}
                          <span className="tabular-nums text-success">
                            {testResult.sample_value}
                          </span>
                        </span>
                        <span className="font-mono text-caption tabular-nums text-text-muted">
                          {formatDurationMs(testResult.latency_ms)}
                        </span>
                      </div>
                      <pre className="mt-2 overflow-x-auto font-mono text-caption text-text-muted">
                        <code>{testResult.sql}</code>
                      </pre>
                    </div>
                  ) : null}

                  {showDiff && latestVersion ? (
                    <div className="rounded-md border border-border bg-surface-2/50 p-4 space-y-2.5">
                      <h3 className="text-caption font-semibold uppercase tracking-wider text-text-muted">
                        Version History Diff
                      </h3>
                      {prevVersion ? (
                        <div className="grid gap-3 sm:grid-cols-2 text-caption">
                          <div className="rounded border border-border bg-surface p-3">
                            <div className="font-semibold text-text-muted">
                              {prevVersion.version} ·{" "}
                              {formatDateTime(prevVersion.updated_at)}
                            </div>
                            <pre className="mt-1.5 whitespace-pre-wrap font-mono text-text-muted">
                              {prevVersion.sql_expression}
                            </pre>
                          </div>
                          <div className="rounded border border-primary/30 bg-primary-soft/30 p-3">
                            <div className="font-semibold text-primary">
                              {latestVersion.version} ·{" "}
                              {formatDateTime(latestVersion.updated_at)}
                            </div>
                            <pre className="mt-1.5 whitespace-pre-wrap font-mono text-text">
                              {latestVersion.sql_expression}
                            </pre>
                          </div>
                        </div>
                      ) : (
                        <p className="text-caption text-text-muted">
                          Only {latestVersion.version} recorded so far (
                          {formatDateTime(latestVersion.updated_at)}).
                        </p>
                      )}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : null}

          {tab === "dimensions" ? (
            <div className="divide-y divide-border rounded-lg border border-border bg-surface">
              {layer.dimensions.map((d) => (
                <div key={d.id} className="flex flex-wrap items-center justify-between gap-2 p-4">
                  <div>
                    <div className="text-body font-semibold text-text">{d.name}</div>
                    <div className="mt-0.5 font-mono text-caption text-text-muted">
                      {d.column} · {d.join_path}
                    </div>
                  </div>
                  <Badge variant={d.status === "approved" ? "success" : "warning"}>
                    {d.status === "approved" ? "Approved" : "AI-draft"}
                  </Badge>
                </div>
              ))}
            </div>
          ) : null}

          {tab === "relationships" ? (
            <div className="divide-y divide-border rounded-lg border border-border bg-surface">
              {layer.relationships.map((r) => (
                <div key={r.id} className="flex flex-wrap items-center justify-between gap-2 p-4">
                  <div>
                    <div className="font-mono text-body font-medium text-text">
                      {r.left_table} → {r.right_table} ({r.cardinality})
                    </div>
                    <div className="mt-0.5 font-mono text-caption text-text-muted">
                      ON {r.on_clause}
                    </div>
                  </div>
                  <Badge variant={r.status === "approved" ? "success" : "warning"}>
                    {r.status === "approved" ? "Approved" : "AI-draft"}
                  </Badge>
                </div>
              ))}
            </div>
          ) : null}

          {tab === "glossary" ? (
            <div className="divide-y divide-border rounded-lg border border-border bg-surface">
              {layer.glossary.map((g) => (
                <div key={g.id} className="flex flex-wrap items-start justify-between gap-2 p-4">
                  <div>
                    <div className="text-body font-semibold text-text">{g.term}</div>
                    <p className="mt-0.5 text-small text-text-muted">{g.definition}</p>
                    <div className="mt-1 font-mono text-caption text-text-muted">
                      {g.sql_rule}
                    </div>
                  </div>
                  <Badge variant={g.status === "approved" ? "success" : "warning"}>
                    {g.status === "approved" ? "Approved" : "AI-draft"}
                  </Badge>
                </div>
              ))}
            </div>
          ) : null}
        </div>
      )}
    </PageContainer>
  );
}
