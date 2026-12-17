import { Suspense, lazy, useEffect, useState } from "react";
import { CheckCircle2, Lock, ShieldAlert, ShieldCheck } from "lucide-react";
import {
  isMockModeEnabled,
  listWorkspaceSources,
  type WorkspaceSourceSummary,
} from "@/api/ask";
import { useRuntimeSettings } from "@/api/runtime";
import { updateSchemaPrivacy } from "@/api/schema";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { ErrorState, LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useHealth } from "@/hooks/useHealth";

const LazySqlViewer = lazy(() => import("@/components/ask/SqlViewer"));

const VALIDATOR_STEPS = [
  "Parse SQL with sqlglot (PostgreSQL dialect)",
  "Enforce single statement (no stacked queries)",
  "Allow SELECT / WITH only (reject DDL & DML)",
  "Block dangerous functions (pg_sleep, pg_read_file, lo_import, dblink)",
  "Verify every table and column exists in allow-listed schema",
  "Enforce LIMIT 1000 row cap when missing",
  "Run EXPLAIN and reject queries above cost threshold (100,000)",
  "Post-execution sanity checks (join explosion, all-NULL, duplicates)",
  "Execute under read-only database role (defense in depth)",
];

export function TrustCenterPage() {
  const health = useHealth();
  const runtime = useRuntimeSettings();
  const { notify } = useToast();
  const [sendSamplesToLlm, setSendSamplesToLlm] = useState(true);
  const [sources, setSources] = useState<WorkspaceSourceSummary[]>([]);

  useEffect(() => {
    if (runtime.data) {
      setSendSamplesToLlm(runtime.data.send_sample_values);
    }
  }, [runtime.data]);

  useEffect(() => {
    if (isMockModeEnabled()) return;
    void listWorkspaceSources().then(setSources);
  }, []);

  const handlePrivacyToggle = async (checked: boolean) => {
    setSendSamplesToLlm(checked);
    const activeSource = sources[0];
    if (!activeSource || isMockModeEnabled()) return;
    try {
      await updateSchemaPrivacy(activeSource.id, checked);
      notify(
        checked
          ? `Sample values enabled for ${activeSource.name}.`
          : `Sample values stripped for ${activeSource.name}.`,
        "success"
      );
    } catch (err) {
      setSendSamplesToLlm(!checked);
      notify(err instanceof Error ? err.message : "Failed to update privacy setting.");
    }
  };

  return (
    <PageContainer>
      <PageHeading
        title="Trust Center"
        description="Inspect database isolation, 9-step SQL validation guardrails, privacy controls, and execution limits."
      />

      {health.isLoading ? (
        <LoadingState label="Checking backend security status..." className="mb-4" />
      ) : null}
      {health.isError ? (
        <div className="mb-4">
          <ErrorState
            message={health.error.message}
            onRetry={() => void health.refetch()}
          />
        </div>
      ) : null}

      <div className="mb-6 grid gap-4 md:grid-cols-2">
        <div className="rounded-lg border border-border bg-surface p-5">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 text-h3 font-semibold text-text">
              <Lock className="h-4 w-4 text-primary" strokeWidth={1.75} aria-hidden="true" />
              <span>Read-Only Database Role</span>
            </span>
            <Badge variant="success">Enforced in DB</Badge>
          </div>
          <p className="mt-2 text-small text-text-muted">
            Target queries execute as a verified read-only role{" "}
            {sources[0] ? (
              <span className="font-mono text-text">({sources[0].name})</span>
            ) : null}{" "}
            with SELECT privileges only and a{" "}
            {runtime.data?.query_timeout_s ?? 10}s statement timeout.
          </p>
        </div>

        <div className="rounded-lg border border-border bg-surface p-5">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 text-h3 font-semibold text-text">
              <ShieldCheck className="h-4 w-4 text-primary" strokeWidth={1.75} aria-hidden="true" />
              <span>LLM Data Privacy</span>
            </span>
            <Switch
              aria-label="Send small sample values to LLM"
              checked={sendSamplesToLlm}
              onCheckedChange={(v) => void handlePrivacyToggle(v)}
            />
          </div>
          <p className="mt-2 text-small text-text-muted">
            Only schema metadata and small sample values are sent to the LLM—never
            full result rows, API keys, or connection passwords.
          </p>
        </div>
      </div>

      {/* 9-step validator pipeline */}
      <div className="mb-6 rounded-lg border border-border bg-surface p-5">
        <h2 className="text-h3 font-semibold text-text">
          9-Step SQL Validation Pipeline
        </h2>
        <p className="mt-1 text-small text-text-muted">
          No generated SQL executes unless every validation check passes.
        </p>
        <ol className="mt-4 grid gap-2 sm:grid-cols-2">
          {VALIDATOR_STEPS.map((step, idx) => (
            <li
              key={step}
              className="flex items-start gap-2.5 rounded-md border border-border bg-surface-2/40 px-3 py-2 text-small text-text"
            >
              <CheckCircle2
                className="mt-0.5 h-4 w-4 shrink-0 text-success"
                aria-hidden="true"
              />
              <span>
                <span className="font-mono text-caption text-text-muted">
                  {idx + 1}.{" "}
                </span>
                {step}
              </span>
            </li>
          ))}
        </ol>
      </div>

      {/* Role-level guardrail SQL */}
      <div className="rounded-lg border border-border bg-surface p-5">
        <div className="mb-3 flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 text-primary" strokeWidth={1.75} aria-hidden="true" />
          <h2 className="text-h3 font-semibold text-text">
            Role-Level Guardrail Policy
          </h2>
        </div>
        <Suspense fallback={<Skeleton className="h-24 w-full" />}>
          <LazySqlViewer
            label="PostgreSQL role enforcement (demo_ro)"
            sql={`ALTER ROLE demo_ro SET statement_timeout = '10s';\nALTER ROLE demo_ro SET default_transaction_read_only = on;`}
          />
        </Suspense>
      </div>
    </PageContainer>
  );
}
