import { useEffect, useState } from "react";
import { BarChart3, Lightbulb, RefreshCw, TrendingUp } from "lucide-react";
import { useNavigate } from "react-router-dom";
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
  isMockModeEnabled,
  listWorkspaceSources,
  type WorkspaceSourceSummary,
} from "@/api/ask";
import { generateInsights, useInsights } from "@/api/insights";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { EmptyState, ErrorState, LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime, formatNumber } from "@/lib/format";

export function InsightsPage() {
  const navigate = useNavigate();
  const { notify } = useToast();
  const insightsQuery = useInsights();
  const [sources, setSources] = useState<WorkspaceSourceSummary[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<string>("");
  const [generating, setGenerating] = useState(false);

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

  const handleGenerate = async () => {
    if (!selectedSourceId) {
      notify("Connect a data source or upload a dataset first.");
      return;
    }
    setGenerating(true);
    try {
      const created = await generateInsights(selectedSourceId);
      await insightsQuery.refetch();
      notify(
        `Generated ${created.length} deterministic insight(s) from actual data.`,
        "success"
      );
    } catch (err) {
      notify(
        err instanceof Error ? err.message : "Failed to generate insights."
      );
    } finally {
      setGenerating(false);
    }
  };

  const items = insightsQuery.data ?? [];
  const chartData = items
    .filter((item) => item.metric_value !== null)
    .slice(0, 8)
    .map((item) => ({
      name: item.title.length > 24 ? `${item.title.slice(0, 22)}...` : item.title,
      value: item.metric_value as number,
    }));

  return (
    <PageContainer>
      <PageHeading
        title="Insights"
        description="Deterministic business findings backed by executed SQL against your connected data sources."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {sources.length > 0 ? (
              <select
                aria-label="Select source for insights"
                value={selectedSourceId}
                onChange={(e) => setSelectedSourceId(e.target.value)}
                className="h-9 rounded-md border border-border bg-surface px-2.5 text-small text-text"
              >
                {sources.map((src) => (
                  <option key={src.id} value={src.id}>
                    {src.name} ({src.dialect})
                  </option>
                ))}
              </select>
            ) : null}
            <Button
              onClick={() => void handleGenerate()}
              disabled={generating || !selectedSourceId}
            >
              <RefreshCw
                className={generating ? "h-4 w-4 animate-spin" : "h-4 w-4"}
                aria-hidden="true"
              />
              <span>{generating ? "Generating..." : "Generate Insights"}</span>
            </Button>
          </div>
        }
      />

      {insightsQuery.isLoading ? (
        <LoadingState label="Loading persisted insights..." className="mb-4" />
      ) : null}
      {insightsQuery.isError ? (
        <div className="mb-4">
          <ErrorState
            message={insightsQuery.error.message}
            onRetry={() => void insightsQuery.refetch()}
          />
        </div>
      ) : null}

      {items.length === 0 && !insightsQuery.isLoading ? (
        <EmptyState
          icon={<Lightbulb className="h-5 w-5" aria-hidden="true" />}
          title="No verified insights generated yet"
          description="TrustSQL never fabricates trends or anomaly charts. Select a connected source and click Generate Insights, or ask questions in Ask TrustSQL."
          action={
            <>
              <Button onClick={() => navigate("/ask")}>Ask TrustSQL</Button>
              <Button variant="outline" onClick={() => navigate("/sources")}>
                Data Sources
              </Button>
            </>
          }
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-5">
          <div className="rounded-lg border bg-card p-4 lg:col-span-3">
            <div className="mb-3 flex items-center justify-between">
              <div className="flex items-center gap-2 text-small font-semibold text-text">
                <BarChart3 className="h-4 w-4 text-primary" aria-hidden="true" />
                <span>Measured Insight Metrics</span>
              </div>
              <Badge variant="neutral">{items.length} persisted</Badge>
            </div>
            {chartData.length > 0 ? (
              <div className="h-[260px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                    <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <Bar dataKey="value" fill="hsl(var(--primary))" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <div className="flex h-[220px] items-center justify-center text-small text-muted-foreground">
                No numeric insight metrics available for charting yet.
              </div>
            )}
          </div>

          <div className="space-y-3 lg:col-span-2">
            {items.map((item) => (
              <div key={item.id} className="rounded-lg border bg-card p-4">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <TrendingUp
                      className="h-3.5 w-3.5 text-primary"
                      aria-hidden="true"
                    />
                    <span className="text-small font-semibold text-text">
                      {item.title}
                    </span>
                  </div>
                  <Badge variant="neutral">{item.kind}</Badge>
                </div>
                <p className="mt-1.5 text-caption text-text-muted">
                  {item.summary}
                </p>
                {item.metric_value !== null ? (
                  <p className="mt-1 font-mono text-small font-medium tabular-nums text-text">
                    Value: {formatNumber(item.metric_value)}
                  </p>
                ) : null}
                <details className="mt-2">
                  <summary className="cursor-pointer text-caption text-primary">
                    Evidence SQL · {formatDateTime(item.created_at)}
                  </summary>
                  <pre className="mt-1.5 overflow-x-auto rounded bg-surface-2 p-2 font-mono text-[11px] text-text">
                    {item.evidence_sql}
                  </pre>
                </details>
              </div>
            ))}
          </div>
        </div>
      )}
    </PageContainer>
  );
}
