import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Database,
  MessageSquareText,
  PlugZap,
  ShieldCheck,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import {
  isMockModeEnabled,
  listWorkspaceSources,
  type WorkspaceSourceSummary,
} from "@/api/ask";
import { useOverview } from "@/api/overview";
import { useRuntimeSettings } from "@/api/runtime";
import type { PinnedKpiCard } from "@/api/types";
import { TrustChip } from "@/components/ask/TrustChip";
import { EmptyState } from "@/components/EmptyState";
import { Sparkline } from "@/components/overview/Sparkline";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { ErrorState, LoadingState } from "@/components/States";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useHealth } from "@/hooks/useHealth";
import { formatCurrency, formatDateTime, formatNumber, formatPercent } from "@/lib/format";
import { cn } from "@/lib/utils";

function formatKpiValue(kpi: PinnedKpiCard): string {
  if (kpi.unit === "currency") {
    return formatCurrency(kpi.value);
  }
  if (kpi.unit === "percent") {
    return formatPercent(kpi.value, { maximumFractionDigits: 1 });
  }
  return formatNumber(kpi.value);
}

export function OverviewPage() {
  const navigate = useNavigate();
  const health = useHealth();
  const overview = useOverview();
  const runtime = useRuntimeSettings();
  const [sources, setSources] = useState<WorkspaceSourceSummary[]>([]);

  useEffect(() => {
    if (isMockModeEnabled()) return;
    void listWorkspaceSources().then(setSources);
  }, []);

  const primarySource = sources[0] ?? null;
  const timeoutS = runtime.data?.query_timeout_s ?? 10;
  const rowLimit = runtime.data?.row_limit ?? 1000;

  const data = overview.data;
  const kpis = data?.pinned_kpis ?? [];
  const attention = data?.needs_attention ?? [];
  const recent = data?.recent_questions ?? [];

  return (
    <PageContainer>
      <PageHeading
        title="Workspace Overview"
        description="Monitor pinned business metrics, items needing review, and recent verified questions."
        actions={
          <>
            {data?.is_illustrative ? (
              <Badge variant="info">Illustrative data</Badge>
            ) : null}
            <Button onClick={() => navigate("/ask")}>
              <MessageSquareText className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
              <span>Ask a Question</span>
            </Button>
          </>
        }
      />

      {health.isLoading ? (
        <LoadingState label="Checking workspace health..." className="mb-5" />
      ) : null}
      {health.isError ? (
        <div className="mb-5">
          <ErrorState
            message={health.error.message}
            onRetry={() => void health.refetch()}
          />
        </div>
      ) : null}

      {/* Data source status strip + workspace summary */}
      <section
        aria-label="Active workspace source"
        className="mb-7 rounded-xl border border-border/80 bg-surface p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-primary-soft text-primary ring-1 ring-primary/20">
              <Database className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
            </div>
            <div>
              <div className="text-body font-semibold text-text">
                {primarySource
                  ? `${primarySource.name} `
                  : isMockModeEnabled()
                    ? "demo_shop "
                    : "No data source connected "}
                <span className="font-normal text-text-muted">
                  (
                  {primarySource
                    ? `${primarySource.dialect} · Read-Only`
                    : isMockModeEnabled()
                      ? "PostgreSQL · Read-Only"
                      : "Connect a DB or upload CSV/ZIP"}
                  )
                </span>
              </div>
              <p className="text-caption text-text-muted">
                {timeoutS}s statement timeout · {formatNumber(rowLimit)} row cap
                {health.data ? ` · ${health.data.service} v${health.data.version}` : ""}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {health.data ? (
              <Badge variant="success">
                <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                <span>API {health.data.status}</span>
              </Badge>
            ) : null}
            <Button variant="outline" size="sm" onClick={() => navigate("/sources")}>
              <PlugZap className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Manage Sources</span>
            </Button>
          </div>
        </div>

        {data?.overview_summary ? (
          <div className="mt-4 grid grid-cols-2 gap-3 border-t border-border/60 pt-4 sm:grid-cols-4">
            <div>
              <div className="text-caption text-text-muted">Connected Sources</div>
              <div className="mt-0.5 font-mono text-h3 font-semibold tabular-nums text-text">
                {formatNumber(data.overview_summary.connected_sources)}
              </div>
            </div>
            <div>
              <div className="text-caption text-text-muted">Uploaded Datasets</div>
              <div className="mt-0.5 font-mono text-h3 font-semibold tabular-nums text-text">
                {formatNumber(data.overview_summary.uploaded_datasets)}
              </div>
            </div>
            <div>
              <div className="text-caption text-text-muted">Staged Tables</div>
              <div className="mt-0.5 font-mono text-h3 font-semibold tabular-nums text-text">
                {formatNumber(data.overview_summary.total_tables)}
              </div>
            </div>
            <div>
              <div className="text-caption text-text-muted">Indexed Records</div>
              <div className="mt-0.5 font-mono text-h3 font-semibold tabular-nums text-text">
                {formatNumber(data.overview_summary.total_records)}
              </div>
            </div>
          </div>
        ) : null}
      </section>

      {/* Pinned KPI cards */}
      <section aria-label="Pinned KPIs" className="mb-6">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-h3 font-semibold text-text">Pinned Metrics</h2>
          <span className="text-caption text-text-muted">
            {kpis.length > 0
              ? "Click any card to open the underlying query"
              : "Pin answers from Ask to track them here"}
          </span>
        </div>

        {kpis.length > 0 ? (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {kpis.map((kpi) => (
              <button
                key={kpi.id}
                type="button"
                onClick={() => navigate(`/ask/${kpi.query_log_id}`)}
                className="flex flex-col justify-between rounded-lg border border-border bg-surface p-4 text-left transition-colors duration-fast hover:border-primary/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-small font-medium text-text-muted">
                      {kpi.title}
                    </span>
                    <span
                      className={cn(
                        "text-caption font-medium tabular-nums",
                        kpi.delta_pct >= 0 ? "text-success" : "text-warning"
                      )}
                    >
                      {kpi.delta_pct > 0 ? "+" : ""}
                      {kpi.delta_pct.toFixed(1)}%
                    </span>
                  </div>
                  <div className="mt-2 text-kpi text-text">
                    {formatKpiValue(kpi)}
                  </div>
                </div>

                <div className="mt-3">
                  <Sparkline
                    values={kpi.sparkline}
                    label={`${kpi.title} 7-period trend`}
                  />
                </div>

                <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2.5">
                  <TrustChip confidence={kpi.confidence} status="answered" />
                  <span className="text-caption text-text-muted">
                    {kpi.metric_label}
                  </span>
                </div>
              </button>
            ))}
          </div>
        ) : (
          <EmptyState
            icon={<MessageSquareText className="h-5 w-5" aria-hidden="true" />}
            title="No pinned metrics yet"
            description="Ask a business question and click Pin to Overview on any verified answer to track KPIs and sparklines here."
            action={
              <Button onClick={() => navigate("/ask")}>
                <span>Ask your first question</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Button>
            }
          />
        )}
      </section>

      {/* Needs attention + Recent questions */}
      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-label="Needs attention" className="lg:col-span-5">
          <h2 className="mb-3 text-h3 font-semibold text-text">
            Needs Attention
          </h2>
          {attention.length > 0 ? (
            <div className="space-y-3">
              {attention.map((item) => (
                <div
                  key={item.id}
                  className="rounded-lg border border-warning/30 bg-warning-soft/50 p-4"
                >
                  <div className="flex items-start gap-2.5">
                    <AlertTriangle
                      className="mt-0.5 h-4 w-4 shrink-0 text-warning"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                    <div className="min-w-0 flex-1">
                      <h3 className="text-body font-medium text-text">
                        {item.title}
                      </h3>
                      <p className="mt-1 text-caption text-text-muted">
                        {item.description}
                      </p>
                      <button
                        type="button"
                        onClick={() => navigate(item.action_path)}
                        className="mt-2 inline-flex items-center gap-1 text-caption font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <span>{item.action_label}</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="rounded-lg border border-border bg-surface p-5 text-small text-text-muted">
              No unverified definitions or low-confidence alerts right now.
            </div>
          )}
        </section>

        <section aria-label="Recent questions" className="lg:col-span-7">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-h3 font-semibold text-text">
              Recent Questions
            </h2>
            <button
              type="button"
              onClick={() => navigate("/history")}
              className="text-caption font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              View all history
            </button>
          </div>

          {recent.length > 0 ? (
            <div className="divide-y divide-border rounded-lg border border-border bg-surface">
              {recent.map((q) => (
                <button
                  key={q.query_log_id}
                  type="button"
                  onClick={() => navigate(`/ask/${q.query_log_id}`)}
                  className="flex w-full flex-col gap-2 px-4 py-3 text-left transition-colors duration-fast hover:bg-surface-2/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0">
                    <div className="truncate text-body font-medium text-text">
                      {q.question}
                    </div>
                    <div className="mt-0.5 text-caption tabular-nums text-text-muted">
                      {formatDateTime(q.created_at)}
                    </div>
                  </div>
                  <div className="shrink-0">
                    <TrustChip confidence={q.confidence} status={q.status} />
                  </div>
                </button>
              ))}
            </div>
          ) : (
            <EmptyState
              title="No recent questions yet"
              description="Questions you run in Ask TrustSQL will appear here with their confidence scores and timestamps."
            />
          )}
        </section>
      </div>
    </PageContainer>
  );
}
