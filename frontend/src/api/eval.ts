import { useQuery } from "@tanstack/react-query";
import {
  authHeaders,
  isMockModeEnabled,
  resolveWorkspaceId,
} from "@/api/ask";
import type { EvalDatasetId, EvalRunSummary } from "@/api/types";

interface BackendEvalRunResponse {
  id: string;
  name: string;
  dataset: string;
  status: string;
  summary: {
    execution_accuracy?: number;
    confident_wrong_rate?: number;
    abstain_rate?: number;
    median_latency_ms?: number;
    ece?: number;
    brier?: number;
  };
  started_at: string;
}

function toBackendDataset(
  dataset: EvalDatasetId
): "demo_shop" | "bird_dev" | "spider_dev" {
  if (dataset === "bird_dev" || dataset === "spider_dev") {
    return dataset;
  }
  return "demo_shop";
}

function mapEvalRun(raw: BackendEvalRunResponse): EvalRunSummary {
  const s = raw.summary ?? {};
  return {
    id: raw.id,
    name: `${raw.name} (${raw.status})`,
    dataset:
      raw.dataset === "demo_shop"
        ? "demo_shop_custom"
        : (raw.dataset as EvalDatasetId),
    started_at: raw.started_at,
    execution_accuracy: s.execution_accuracy ?? 0,
    confident_wrong_rate: s.confident_wrong_rate ?? 0,
    ece: s.ece ?? 0,
    brier_score: s.brier ?? 0,
    abstain_rate: s.abstain_rate ?? 0,
    median_latency_ms: s.median_latency_ms ?? 0,
    ablation: [],
    failures: [],
  };
}

export function useEvalRuns() {
  const mockMode = isMockModeEnabled();

  return useQuery<EvalRunSummary[]>({
    queryKey: ["eval-runs", mockMode ? "mock" : "live"],
    staleTime: 30_000,
    queryFn: async () => {
      if (!import.meta.env.PROD && mockMode) {
        const { getMockEvalRuns } = await import("@/api/mock");
        return getMockEvalRuns();
      }
      const workspaceId = await resolveWorkspaceId();
      if (!workspaceId) {
        return [];
      }
      const res = await fetch(
        `/api/eval/runs?workspace_id=${encodeURIComponent(workspaceId)}`,
        { headers: authHeaders() }
      );
      if (!res.ok) {
        return [];
      }
      const raw = (await res.json()) as BackendEvalRunResponse[];
      return raw.map(mapEvalRun);
    },
  });
}

export async function startEvalRun(
  dataset: EvalDatasetId
): Promise<EvalRunSummary | null> {
  if (!import.meta.env.PROD && isMockModeEnabled()) {
    const { getMockEvalRuns } = await import("@/api/mock");
    const base = getMockEvalRuns()[0];
    return {
      ...base,
      id: `run_mock_${Date.now().toString(36)}`,
      dataset,
      started_at: new Date().toISOString(),
    };
  }
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    return null;
  }
  const res = await fetch("/api/eval/run", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({
      workspace_id: workspaceId,
      name: `ui_${dataset}`,
      dataset: toBackendDataset(dataset),
      config_key: "F",
    }),
  });
  if (!res.ok) {
    return null;
  }
  const raw = (await res.json()) as BackendEvalRunResponse;
  return mapEvalRun(raw);
}
