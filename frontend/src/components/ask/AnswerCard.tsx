import { Suspense, lazy, memo, useState, useTransition } from "react";
import {
  AlertTriangle,
  BarChart2,
  BookPlus,
  Check,
  ChevronDown,
  ChevronRight,
  CircleHelp,
  Copy,
  Download,
  Info,
  LayoutGrid,
  Pin,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  ShieldX,
  Table2,
  ThumbsDown,
  ThumbsUp,
  Wrench,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import { downloadAskExport, isMockModeEnabled } from "@/api/ask";
import { saveAnswerToDashboard, type WidgetType } from "@/api/dashboards";
import type {
  AskClarifyRequest,
  AskResponse,
  AskThreadItem,
  CellValue,
} from "@/api/types";
import { AnswerDetailsContent } from "@/components/ask/AnswerDetailsContent";
import { StageStepper } from "@/components/ask/StageStepper";
import { TrustChip } from "@/components/ask/TrustChip";
import { useDetailsDrawer } from "@/components/DetailsDrawer";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { formatMeasureValue } from "@/lib/chartInference";
import { formatNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

const LazyChartPanel = lazy(() => import("@/components/ask/ChartPanel"));
const LazyResultTable = lazy(() =>
  import("@/components/ask/ResultTable").then((m) => ({
    default: m.ResultTable,
  }))
);

interface AnswerCardProps {
  item: AskThreadItem;
  onCancel: (id: string) => void;
  onRetry: (question: string) => void;
  onRephrase: (question: string) => void;
  onClarify: (itemId: string, req: AskClarifyRequest) => void;
  onFeedback: (itemId: string, rating: "helpful" | "not_right") => void;
  onPin: (itemId: string) => void;
}

function formatCellValue(col: string, val: CellValue): string {
  if (val === null || val === undefined) {
    return "—";
  }
  if (typeof val === "number") {
    return formatMeasureValue(col, val);
  }
  return String(val);
}

function buildHeadline(response: AskResponse): {
  kpi?: string;
  text: string;
} {
  const answer = response.answer;
  if (!answer || answer.rows.length === 0) {
    return { text: "No matching rows returned for this question." };
  }
  if (answer.rows.length === 1 && answer.columns.length === 1) {
    const col = answer.columns[0];
    const val = answer.rows[0][col];
    return {
      kpi: formatCellValue(col, val),
      text: col.replace(/_/g, " "),
    };
  }
  const firstRow = answer.rows[0];
  const labelCol = answer.columns[0];
  const measureCol = answer.columns[1] ?? answer.columns[0];
  const topLabel = String(firstRow[labelCol] ?? "Top result");
  const topVal = formatCellValue(measureCol, firstRow[measureCol]);
  return {
    text: `${topLabel} leads with ${topVal} (${answer.row_count} ${
      answer.row_count === 1 ? "row" : "rows"
    } returned).`,
  };
}

function AnswerCardInner({
  item,
  onCancel,
  onRetry,
  onRephrase,
  onClarify,
  onFeedback,
  onPin,
}: AnswerCardProps) {
  const navigate = useNavigate();
  const { notify } = useToast();
  const { openDetails } = useDetailsDrawer();

  const [viewMode, setViewMode] = useState<"chart" | "table">("table");
  const [, startTransition] = useTransition();
  const [showAssumptions, setShowAssumptions] = useState(false);
  const [showBestAttempt, setShowBestAttempt] = useState(false);
  const [selectedClarifyId, setSelectedClarifyId] = useState<string>("");
  const [clarifyText, setClarifyText] = useState("");
  const [copiedId, setCopiedId] = useState(false);
  const [savingToDash, setSavingToDash] = useState(false);

  if (item.is_running) {
    return (
      <StageStepper
        question={item.question}
        currentStage={item.current_stage ?? "understanding"}
        onCancel={() => onCancel(item.id)}
      />
    );
  }

  const res = item.response;
  if (!res) {
    return null;
  }

  if (res.status === "needs_clarification" && res.clarification) {
    const clar = res.clarification;
    const activeChoice = selectedClarifyId || clar.default_option_id || "";

    return (
      <article
        aria-live="polite"
        className="rounded-lg border border-border bg-surface p-5"
      >
        <p className="text-small text-text-muted">{item.question}</p>
        <div className="mt-2 flex items-center gap-2">
          <Badge variant="info">
            <CircleHelp className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <span>Clarification needed</span>
          </Badge>
          {res.is_illustrative ? (
            <Badge variant="neutral">Illustrative data</Badge>
          ) : null}
        </div>
        <h2 className="mt-3 text-h3 font-semibold text-text">
          {clar.question_text}
        </h2>

        <div
          role="radiogroup"
          aria-label={clar.question_text}
          className="mt-4 grid gap-2.5"
        >
          {clar.options.map((opt) => {
            const checked = activeChoice === opt.id;
            return (
              <label
                key={opt.id}
                className={cn(
                  "flex cursor-pointer items-start gap-3 rounded-lg border p-3.5 transition-colors duration-fast",
                  checked
                    ? "border-primary bg-primary-soft/60"
                    : "border-border bg-surface hover:bg-surface-2/60"
                )}
              >
                <input
                  type="radio"
                  name={`clarify-${item.id}`}
                  value={opt.id}
                  checked={checked}
                  onChange={() => setSelectedClarifyId(opt.id)}
                  className="mt-1 h-4 w-4 accent-primary"
                />
                <div className="min-w-0 flex-1">
                  <div className="text-body font-medium text-text">
                    {opt.label}
                  </div>
                  <p className="mt-0.5 text-small text-text-muted">
                    {opt.meaning}
                  </p>
                  {opt.example ? (
                    <p className="mt-1 font-mono text-caption tabular-nums text-text-muted">
                      Example: {opt.example}
                    </p>
                  ) : null}
                </div>
              </label>
            );
          })}
        </div>

        <div className="mt-4 flex flex-col gap-2.5 sm:flex-row sm:items-center">
          <Input
            aria-label="Additional clarification note"
            value={clarifyText}
            onChange={(e) => setClarifyText(e.target.value)}
            placeholder="Or specify in your own words…"
            className="flex-1"
          />
          <div className="flex items-center gap-2">
            {clar.default_option_id ? (
              <button
                type="button"
                onClick={() =>
                  onClarify(item.id, {
                    query_log_id: res.query_log_id,
                    selected_option_id: clar.default_option_id,
                    use_default: true,
                  })
                }
                className="text-small font-medium text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                Use my default
              </button>
            ) : null}
            <Button
              type="button"
              onClick={() =>
                onClarify(item.id, {
                  query_log_id: res.query_log_id,
                  selected_option_id: activeChoice || undefined,
                  free_text: clarifyText.trim() || undefined,
                })
              }
            >
              Continue
            </Button>
          </div>
        </div>
      </article>
    );
  }

  if (res.status === "abstained") {
    return (
      <article
        aria-live="polite"
        className="rounded-lg border border-warning/30 bg-warning-soft/50 p-5"
      >
        <p className="text-small text-text-muted">{item.question}</p>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <TrustChip confidence={res.confidence} status="abstained" />
          {res.is_illustrative ? (
            <Badge variant="neutral">Illustrative data</Badge>
          ) : null}
        </div>
        <h2 className="mt-3 text-h3 font-semibold text-text">
          I can&apos;t answer this reliably yet
        </h2>
        <p className="mt-1 text-small text-text-muted">
          {res.warnings[0] ??
            "Confidence fell below the safety threshold for a trustworthy answer."}
        </p>

        <div className="mt-4 flex flex-wrap gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => onRephrase(item.question)}
          >
            Rephrase
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => navigate("/definitions")}
          >
            <BookPlus className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <span>Add a definition</span>
          </Button>
          {res.sql ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setShowBestAttempt((prev) => !prev)}
            >
              {showBestAttempt ? (
                <ChevronDown className="h-4 w-4" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-4 w-4" aria-hidden="true" />
              )}
              <span>Show best attempt</span>
            </Button>
          ) : null}
        </div>

        {showBestAttempt && res.sql ? (
          <div className="mt-3 rounded-md border border-warning/30 bg-surface p-3">
            <div className="mb-1.5 flex items-center gap-2">
              <Badge variant="warning">Unverified best attempt</Badge>
            </div>
            <pre className="overflow-x-auto font-mono text-caption text-text">
              <code>{res.sql}</code>
            </pre>
          </div>
        ) : null}
      </article>
    );
  }

  if (res.status === "blocked") {
    return (
      <article
        aria-live="polite"
        className="rounded-lg border border-danger/30 bg-danger-soft p-5"
      >
        <p className="text-small text-text-muted">{item.question}</p>
        <div className="mt-3 flex items-start gap-3">
          <ShieldX
            className="mt-0.5 h-5 w-5 shrink-0 text-danger"
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <div>
            <h2 className="text-h3 font-semibold text-text">
              Blocked for safety
            </h2>
            <p className="mt-1 text-small text-text-muted">
              Reason class:{" "}
              <span className="font-medium text-text">
                {res.blocked_reason_class ?? "Unsafe SQL operation detected"}
              </span>
            </p>
          </div>
        </div>
      </article>
    );
  }

  if (res.status === "error" || res.status === "cancelled") {
    const isCancelled =
      res.status === "cancelled" || res.error_code === "CANCELLED";
    const handleCopyReqId = async () => {
      try {
        await navigator.clipboard.writeText(res.query_log_id);
        setCopiedId(true);
        window.setTimeout(() => setCopiedId(false), 1800);
      } catch {
        notify("Could not copy request ID.");
      }
    };

    return (
      <article
        role="alert"
        className="rounded-lg border border-danger/30 bg-danger-soft p-5"
      >
        <p className="text-small text-text-muted">{item.question}</p>
        <div className="mt-3 flex items-start gap-2.5">
          <AlertTriangle
            className="mt-0.5 h-5 w-5 shrink-0 text-danger"
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <div className="flex-1">
            <h2 className="text-lead font-semibold text-text">
              {isCancelled ? "Query cancelled" : "Could not complete this query"}
            </h2>
            <p className="mt-1 text-small text-text-muted">
              {res.error_message ??
                (isCancelled
                  ? "This query was cancelled before completion."
                  : "An unexpected service error occurred.")}
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => onRetry(item.question)}
              >
                <RefreshCw className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                <span>Retry</span>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void handleCopyReqId()}
              >
                {copiedId ? (
                  <Check className="h-4 w-4 text-success" aria-hidden="true" />
                ) : (
                  <Copy className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                )}
                <span>Copy request ID ({res.query_log_id})</span>
              </Button>
            </div>
          </div>
        </div>
      </article>
    );
  }

  // Answered state
  const headline = buildHeadline(res);
  const lowConfidence =
    res.confidence !== null && res.confidence.score < 0.8;

  const handleCopyAnswer = async () => {
    const text = headline.kpi ? `${headline.kpi} — ${headline.text}` : headline.text;
    try {
      await navigator.clipboard.writeText(text);
      notify("Answer copied to clipboard.", "success");
    } catch {
      notify("Copy failed.");
    }
  };

  const handleExportCsv = () => {
    if (!res.answer || res.answer.rows.length === 0) {
      notify("No tabular rows to export.");
      return;
    }
    const cols = res.answer.columns;
    const csvRows = [
      cols.join(","),
      ...res.answer.rows.map((r) =>
        cols.map((c) => JSON.stringify(r[c] ?? "")).join(",")
      ),
    ];
    const blob = new Blob([csvRows.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${res.query_log_id}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    notify("CSV exported.", "success");
  };

  const handleSaveToDashboard = async () => {
    if (!res.sql) {
      notify("No validated SQL available to save.");
      return;
    }
    setSavingToDash(true);
    try {
      const wType: WidgetType =
        res.chart_hint === "kpi" ||
        res.chart_hint === "line" ||
        res.chart_hint === "bar"
          ? res.chart_hint
          : "table";
      const saved = await saveAnswerToDashboard({
        sourceId: item.connection_id,
        queryLogId: res.query_log_id,
        question: item.question,
        sql: res.sql,
        widgetType: wType,
      });
      notify("Saved widget to BI Dashboard.", "success");
      navigate(`/dashboards/${saved.dashboardId}`);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not save to dashboard.");
    } finally {
      setSavingToDash(false);
    }
  };

  const handleOpenDetails = () => {
    openDetails({
      title: "Answer Details",
      description: `Query ID: ${res.query_log_id}`,
      content: <AnswerDetailsContent question={item.question} response={res} />,
    });
  };

  return (
    <article
      aria-live="polite"
      className="rounded-lg border border-border bg-surface p-5"
    >
      {/* Low-confidence banner */}
      {lowConfidence ? (
        <div
          role="status"
          className="mb-4 flex items-center gap-2 rounded-md border border-warning/30 bg-warning-soft px-3 py-2 text-caption font-medium text-warning"
        >
          <ShieldAlert className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
          <span>Check this answer before using it</span>
        </div>
      ) : null}

      {/* Question echo (13px muted) */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-small text-text-muted">{item.question}</p>
        {res.is_illustrative ? (
          <Badge variant="neutral">Illustrative data</Badge>
        ) : null}
      </div>

      {/* Headline */}
      <div className="mt-3">
        {headline.kpi ? (
          <div>
            <div className="text-kpi text-text">{headline.kpi}</div>
            <p className="mt-1 text-small capitalize text-text-muted">
              {headline.text}
            </p>
          </div>
        ) : (
          <h2 className="text-h2 font-semibold text-text">{headline.text}</h2>
        )}
      </div>

      {/* Chart / Table preview + switch */}
      {res.answer && res.answer.rows.length > 0 ? (
        <div className="mt-4">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-caption tabular-nums text-text-muted">
              {formatNumber(res.answer.row_count)}{" "}
              {res.answer.row_count === 1 ? "row" : "rows"}
              {res.answer.truncated ? " · Showing first 1,000" : ""}
            </span>
            <div
              role="group"
              aria-label="Result view mode"
              className="inline-flex rounded-md border border-border bg-surface-2 p-0.5"
            >
              <button
                type="button"
                aria-pressed={viewMode === "table"}
                onClick={() => setViewMode("table")}
                className={cn(
                  "inline-flex items-center gap-1 rounded-[6px] px-2 py-1 text-caption font-medium",
                  viewMode === "table"
                    ? "bg-surface text-text"
                    : "text-text-muted hover:text-text"
                )}
              >
                <Table2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Table</span>
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "chart"}
                onClick={() => startTransition(() => setViewMode("chart"))}
                className={cn(
                  "inline-flex items-center gap-1 rounded-[6px] px-2 py-1 text-caption font-medium",
                  viewMode === "chart"
                    ? "bg-surface text-text"
                    : "text-text-muted hover:text-text"
                )}
              >
                <BarChart2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Chart</span>
              </button>
            </div>
          </div>

          {viewMode === "table" ? (
            <Suspense
              fallback={
                <div className="rounded-md border border-border p-4">
                  <Skeleton className="h-[140px] w-full" />
                </div>
              }
            >
              <LazyResultTable answer={res.answer} caption={item.question} />
            </Suspense>
          ) : (
            <Suspense
              fallback={
                <div className="rounded-md border border-border p-4">
                  <Skeleton className="h-[220px] w-full" />
                </div>
              }
            >
              <LazyChartPanel
                answer={res.answer}
                onSwitchToTable={() => setViewMode("table")}
              />
            </Suspense>
          )}
        </div>
      ) : null}

      {/* Trust bar */}
      <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-border pt-3">
        <TrustChip confidence={res.confidence} status={res.status} />

        {res.semantic_verification?.verified ? (
          <Badge variant="success">
            <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Semantically Verified</span>
          </Badge>
        ) : null}

        {res.metric_badge ? (
          <Badge variant={res.metric_badge.approved ? "primary" : "warning"}>
            <span>
              {res.metric_badge.approved
                ? `Approved metric: ${res.metric_badge.name} ${res.metric_badge.version}`
                : "Estimated definition"}
            </span>
          </Badge>
        ) : null}

        {res.assumptions.length > 0 ? (
          <button
            type="button"
            onClick={() => setShowAssumptions((prev) => !prev)}
            className="inline-flex items-center gap-1 rounded-full border border-border bg-surface-2 px-2.5 py-0.5 text-caption font-medium text-text-muted hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <span>Assumptions ({res.assumptions.length})</span>
          </button>
        ) : null}
      </div>

      {showAssumptions && res.assumptions.length > 0 ? (
        <ul className="mt-2 list-disc space-y-1 rounded-md border border-border bg-surface-2/50 py-2 pl-7 pr-3 text-caption text-text-muted">
          {res.assumptions.map((a) => (
            <li key={a}>{a}</li>
          ))}
        </ul>
      ) : null}

      {/* How this was calculated */}
      {res.explanation.length > 0 ? (
        <div className="mt-4 rounded-md border border-border bg-surface-2/40 p-3.5">
          <h3 className="text-caption font-semibold uppercase tracking-wider text-text-muted">
            How this was calculated
          </h3>
          <ol className="mt-2 list-decimal space-y-1 pl-5 text-small text-text">
            {res.explanation.slice(0, 6).map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </div>
      ) : null}

      {/* Action bar */}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            variant={item.feedback === "helpful" ? "default" : "ghost"}
            size="sm"
            onClick={() => onFeedback(item.id, "helpful")}
          >
            <ThumbsUp className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <span>Helpful</span>
          </Button>
          <Button
            variant={item.feedback === "not_right" ? "danger" : "ghost"}
            size="sm"
            onClick={() => onFeedback(item.id, "not_right")}
          >
            <ThumbsDown className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <span>Not right</span>
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={handleOpenDetails}
          >
            <Wrench className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <span>Fix answer</span>
          </Button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <Button variant="ghost" size="sm" onClick={() => void handleCopyAnswer()}>
            <Copy className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <span>Copy</span>
          </Button>
          <Button variant="ghost" size="sm" onClick={handleExportCsv}>
            <Download className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <span>Export CSV</span>
          </Button>
          {!isMockModeEnabled() && res.answer && res.answer.rows.length > 0 ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() =>
                void downloadAskExport(res.query_log_id, "xlsx")
                  .then(() => notify("Exported Excel (.xlsx).", "success"))
                  .catch((e) =>
                    notify(e instanceof Error ? e.message : "Excel export failed.")
                  )
              }
            >
              <Download className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
              <span>Excel</span>
            </Button>
          ) : null}
          {!isMockModeEnabled() && res.sql ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() =>
                void downloadAskExport(res.query_log_id, "sql")
                  .then(() => notify("Exported SQL file.", "success"))
                  .catch((e) =>
                    notify(e instanceof Error ? e.message : "SQL export failed.")
                  )
              }
            >
              <Download className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
              <span>SQL</span>
            </Button>
          ) : null}
          <Button
            variant={item.pinned ? "secondary" : "ghost"}
            size="sm"
            onClick={() => onPin(item.id)}
          >
            <Pin className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <span>{item.pinned ? "Pinned" : "Pin to Overview"}</span>
          </Button>
          {res.sql ? (
            <Button
              variant="ghost"
              size="sm"
              disabled={savingToDash}
              onClick={() => void handleSaveToDashboard()}
            >
              <LayoutGrid className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
              <span>{savingToDash ? "Saving..." : "Save to Dashboard"}</span>
            </Button>
          ) : null}
          <Button variant="outline" size="sm" onClick={handleOpenDetails}>
            <Info className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            <span>Details</span>
          </Button>
        </div>
      </div>
    </article>
  );
}

export const AnswerCard = memo(AnswerCardInner);
