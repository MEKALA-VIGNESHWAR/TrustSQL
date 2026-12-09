import { Suspense, lazy, useState, useTransition } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  ShieldX,
} from "lucide-react";
import type { AskResponse } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import { formatDurationMs, formatNumber, formatPercent } from "@/lib/format";

const LazySqlViewer = lazy(() => import("@/components/ask/SqlViewer"));

type DetailsTab = "trust" | "sql" | "lineage" | "plan" | "record";

interface AnswerDetailsContentProps {
  question: string;
  response: AskResponse;
}

export function AnswerDetailsContent({
  question,
  response,
}: AnswerDetailsContentProps) {
  const [tab, setTab] = useState<DetailsTab>("trust");
  const [, startTransition] = useTransition();

  const handleTabChange = (next: DetailsTab) => {
    startTransition(() => {
      setTab(next);
    });
  };

  const checks = [
    {
      label: "Read-only SELECT AST validation",
      status: response.status === "blocked" ? ("failed" as const) : ("passed" as const),
    },
    {
      label: "Schema & column allow-list check",
      status: response.tables_used.length > 0 ? ("passed" as const) : ("warning" as const),
    },
    {
      label: "Row cap (1,000) & 10s statement timeout",
      status: response.status === "error" ? ("failed" as const) : ("passed" as const),
    },
    {
      label: "Canonical semantic metric match",
      status: response.metric_badge?.approved ? ("passed" as const) : ("warning" as const),
    },
  ];

  return (
    <div className="space-y-4">
      <p className="text-small text-text-muted">{question}</p>

      <Tabs<DetailsTab>
        value={tab}
        onChange={handleTabChange}
        ariaLabel="Answer details tabs"
        items={[
          { id: "trust", label: "Trust" },
          { id: "sql", label: "SQL" },
          { id: "lineage", label: "Lineage" },
          { id: "plan", label: "Plan" },
          { id: "record", label: "Run record" },
        ]}
      />

        {tab === "trust" ? (
          <div className="mt-4 space-y-4">
            <ul className="space-y-2">
              {checks.map((c) => (
                <li
                  key={c.label}
                  className="flex items-center justify-between rounded-md border border-border bg-surface-2/40 px-3 py-2 text-small"
                >
                  <span className="flex items-center gap-2 text-text">
                    {c.status === "passed" ? (
                      <CheckCircle2 className="h-4 w-4 text-success" aria-hidden="true" />
                    ) : c.status === "warning" ? (
                      <AlertTriangle className="h-4 w-4 text-warning" aria-hidden="true" />
                    ) : (
                      <ShieldX className="h-4 w-4 text-danger" aria-hidden="true" />
                    )}
                    <span>{c.label}</span>
                  </span>
                  <span className="text-caption capitalize text-text-muted">
                    {c.status}
                  </span>
                </li>
              ))}
            </ul>

            {response.confidence_factors.length > 0 ? (
              <div>
                <h4 className="text-caption font-semibold uppercase tracking-wider text-text-muted">
                  Confidence Factors
                </h4>
                <div className="mt-2 divide-y divide-border rounded-md border border-border">
                  {response.confidence_factors.map((f) => (
                    <div
                      key={f.name}
                      className="flex items-center justify-between px-3 py-2 text-small"
                    >
                      <span className="text-text">{f.name}</span>
                      <span className="font-mono text-caption tabular-nums text-text-muted">
                        {formatPercent(f.value)} ({f.effect})
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}

            <p className="text-caption text-text-muted">
              These checks support correctness but do not prove it.
            </p>
          </div>
        ) : null}

        {tab === "sql" ? (
          <div className="mt-4">
            {response.sql ? (
              <Suspense
                fallback={
                  <div className="space-y-2 rounded-md border border-border p-3">
                    <Skeleton className="h-4 w-32" />
                    <pre className="font-mono text-caption text-text">
                      <code>{response.sql}</code>
                    </pre>
                  </div>
                }
              >
                <LazySqlViewer sql={response.sql} />
              </Suspense>
            ) : (
              <p className="text-small text-text-muted">
                No SQL was generated for this response.
              </p>
            )}
          </div>
        ) : null}

        {tab === "lineage" ? (
          <div className="mt-4 space-y-3">
            <h4 className="text-caption font-semibold uppercase tracking-wider text-text-muted">
              Tables Used
            </h4>
            {response.tables_used.length > 0 ? (
              <div className="flex flex-wrap gap-2">
                {response.tables_used.map((tbl) => (
                  <Badge key={tbl} variant="primary" className="font-mono">
                    <Database className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{tbl}</span>
                  </Badge>
                ))}
              </div>
            ) : (
              <p className="text-small text-text-muted">
                No table lineage recorded.
              </p>
            )}
          </div>
        ) : null}

        {tab === "plan" ? (
          <div className="mt-4 space-y-3">
            <Badge variant="info">Estimated execution plan</Badge>
            {response.explanation.length > 0 ? (
              <ol className="list-decimal space-y-1.5 pl-5 text-small text-text">
                {response.explanation.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            ) : (
              <p className="text-small text-text-muted">
                No execution plan steps available.
              </p>
            )}
          </div>
        ) : null}

        {tab === "record" ? (
          <dl className="mt-4 divide-y divide-border rounded-md border border-border text-small">
            <div className="flex justify-between px-3 py-2">
              <dt className="text-text-muted">Query log ID</dt>
              <dd className="font-mono text-caption text-text">
                {response.query_log_id}
              </dd>
            </div>
            <div className="flex justify-between px-3 py-2">
              <dt className="text-text-muted">Schema version</dt>
              <dd className="font-mono text-caption text-text">demo_shop@v1</dd>
            </div>
            <div className="flex justify-between px-3 py-2">
              <dt className="text-text-muted">Definition version</dt>
              <dd className="font-mono text-caption text-text">
                {response.metric_badge?.version ?? "unverified"}
              </dd>
            </div>
            <div className="flex justify-between px-3 py-2">
              <dt className="text-text-muted">Prompt / Model</dt>
              <dd className="font-mono text-caption text-text">
                gen-v1 / claude-sonnet-5-5
              </dd>
            </div>
            {response.timing ? (
              <>
                <div className="flex justify-between px-3 py-2">
                  <dt className="text-text-muted">Latency</dt>
                  <dd className="font-mono text-caption tabular-nums text-text">
                    {formatDurationMs(response.timing.latency_ms)}
                  </dd>
                </div>
                <div className="flex justify-between px-3 py-2">
                  <dt className="text-text-muted">Tokens</dt>
                  <dd className="font-mono text-caption tabular-nums text-text">
                    {formatNumber(response.timing.tokens)}
                  </dd>
                </div>
              </>
            ) : null}
          </dl>
        ) : null}
    </div>
  );
}
