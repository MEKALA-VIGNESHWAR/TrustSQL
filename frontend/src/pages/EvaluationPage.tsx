import { Suspense, lazy, useEffect, useState } from "react";
import { BarChart3, Play } from "lucide-react";
import { isMockModeEnabled } from "@/api/ask";
import { startEvalRun, useEvalRuns } from "@/api/eval";
import type { EvalDatasetId, EvalRunSummary } from "@/api/types";
import { EmptyState } from "@/components/EmptyState";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { formatDurationMs, formatNumber, formatPercent } from "@/lib/format";

const LazyChartPanel = lazy(() => import("@/components/ask/ChartPanel"));

export function EvaluationPage() {
  const { notify } = useToast();
  const evalQuery = useEvalRuns();
  const mockMode = isMockModeEnabled();

  const [runs, setRuns] = useState<EvalRunSummary[]>([]);
  const [dataset, setDataset] = useState<EvalDatasetId>("demo_shop_custom");
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    if (evalQuery.data) {
      setRuns(evalQuery.data);
    }
  }, [evalQuery.data]);

  const activeRun = runs[0] ?? null;

  const handleStartRun = async () => {
    setStarting(true);
    try {
      const created = await startEvalRun(dataset);
      if (!created) {
        notify("Evaluation endpoint (/api/eval/run) is not active yet.");
        return;
      }
      setRuns((prev) => [created, ...prev]);
      notify(`Started evaluation run on ${dataset}.`, "success");
    } finally {
      setStarting(false);
    }
  };

  const provenanceBadge = (() => {
    if (mockMode) {
      return { label: "Illustrative data", variant: "info" as const };
    }
    if (!activeRun) {
      return null;
    }
    if (activeRun.is_live_provider) {
      return {
        label: `Live Pipeline (${activeRun.provider ?? "LLM"})`,
        variant: "success" as const,
      };
    }
    if (
      activeRun.evaluation_mode === "deterministic_fake_integration_test" ||
      activeRun.evaluation_mode === "real_pipeline"
    ) {
      return {
        label: "FakeLLM Integration Test",
        variant: "warning" as const,
      };
    }
    if (activeRun.evaluation_mode) {
      return {
        label: `Offline Check (${activeRun.evaluation_mode})`,
        variant: "warning" as const,
      };
    }
    return null;
  })();

  const metrics = [
    {
      label: "Execution Accuracy",
      value: !activeRun
        ? "—"
        : activeRun.execution_accuracy === null
          ? "Unavailable"
          : formatPercent(activeRun.execution_accuracy),
      target: "SQL-answerable items only",
    },
    {
      label: "Confident-Wrong Rate",
      value: !activeRun
        ? "—"
        : activeRun.confident_wrong_rate === null
          ? "Unavailable"
          : formatPercent(activeRun.confident_wrong_rate, {
              maximumFractionDigits: 1,
            }),
      target: "< 5%",
    },
    {
      label: "Expected Calibration Error",
      value: !activeRun
        ? "—"
        : activeRun.ece === null
          ? "Unavailable"
          : activeRun.ece.toFixed(3),
      target: "< 0.10",
    },
    {
      label: "Brier Score",
      value: !activeRun
        ? "—"
        : activeRun.brier_score === null
          ? "Unavailable"
          : activeRun.brier_score.toFixed(3),
      target: "Lower is better",
    },
    {
      label: "Abstention Rate",
      value: !activeRun
        ? "—"
        : activeRun.abstain_rate === null
          ? "Unavailable"
          : formatPercent(activeRun.abstain_rate),
      target: "Tracked per dataset",
    },
    {
      label: "Median Latency",
      value: !activeRun
        ? "—"
        : activeRun.median_latency_ms === null
          ? "Unavailable"
          : formatDurationMs(activeRun.median_latency_ms),
      target: "< 6 s",
    },
  ];

  return (
    <PageContainer>
      <PageHeading
        title="Evaluation Dashboard"
        description="Track execution accuracy, confidence calibration, abstention, and ablation runs across datasets."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {provenanceBadge ? (
              <Badge variant={provenanceBadge.variant}>
                {provenanceBadge.label}
              </Badge>
            ) : null}
            <select
              aria-label="Evaluation dataset"
              value={dataset}
              onChange={(e) => setDataset(e.target.value as EvalDatasetId)}
              className="h-9 rounded-md border border-border bg-surface px-3 text-caption font-medium text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <option value="demo_shop_custom">demo_shop_custom</option>
              <option value="bird_dev">bird_dev</option>
              <option value="spider_dev">spider_dev</option>
            </select>
            <Button
              size="sm"
              disabled={starting}
              onClick={() => void handleStartRun()}
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{starting ? "Starting..." : "Start run"}</span>
            </Button>
          </div>
        }
      />

      {evalQuery.isLoading ? (
        <LoadingState label="Loading evaluation runs..." className="mb-4" />
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {metrics.map((m) => (
          <div
            key={m.label}
            className="rounded-lg border border-border bg-surface p-4"
          >
            <div className="text-caption font-medium text-text-muted">
              {m.label}
            </div>
            <div className="mt-1.5 text-kpi text-text">{m.value}</div>
            <div className="mt-1 text-caption text-text-muted">
              Target: {m.target}
            </div>
          </div>
        ))}
      </div>

      {activeRun ? (
        <div className="mt-6 space-y-6">
          <div className="rounded-lg border border-border bg-surface p-5">
            <h2 className="mb-3 text-h3 font-semibold text-text">
              Ablation Accuracy ({activeRun.dataset})
            </h2>
            <Suspense fallback={<Skeleton className="h-[220px] w-full" />}>
              <LazyChartPanel
                answer={{
                  columns: ["config", "accuracy_pct"],
                  rows: activeRun.ablation.map((a) => ({
                    config: a.config,
                    accuracy_pct: a.accuracy_pct,
                  })),
                  row_count: activeRun.ablation.length,
                  truncated: false,
                }}
                onSwitchToTable={() => undefined}
              />
            </Suspense>
          </div>

          {activeRun.failures.length > 0 ? (
            <div className="overflow-x-auto rounded-lg border border-border bg-surface">
              <div className="border-b border-border bg-surface-2 px-4 py-2.5 text-caption font-semibold text-text-muted">
                Failure Cases ({formatNumber(activeRun.failures.length)})
              </div>
              <table className="w-full border-collapse text-left text-small">
                <thead>
                  <tr className="border-b border-border text-caption text-text-muted">
                    <th scope="col" className="px-4 py-2">Question</th>
                    <th scope="col" className="px-4 py-2">Error Type</th>
                    <th scope="col" className="px-4 py-2">Gold SQL</th>
                    <th scope="col" className="px-4 py-2">Predicted SQL</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {activeRun.failures.map((f) => (
                    <tr key={f.id}>
                      <td className="px-4 py-2.5 text-text">{f.question}</td>
                      <td className="px-4 py-2.5">
                        <Badge variant="warning">{f.error_type}</Badge>
                      </td>
                      <td className="px-4 py-2.5 font-mono text-caption text-text-muted">
                        {f.gold_sql}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-caption text-danger">
                        {f.pred_sql}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
      ) : (
        <div className="mt-6">
          <EmptyState
            icon={<BarChart3 className="h-5 w-5" aria-hidden="true" />}
            title="No evaluation runs recorded"
            description="Evaluation results, ablation charts, and failure audits will appear here once /api/eval/runs is executed."
          />
        </div>
      )}
    </PageContainer>
  );
}
