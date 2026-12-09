import { useQuery } from "@tanstack/react-query";
import { isMockModeEnabled } from "@/api/ask";
import { getMockEvalRuns } from "@/api/mock";
import type { EvalDatasetId, EvalRunSummary } from "@/api/types";

export function useEvalRuns() {
  const mockMode = isMockModeEnabled();

  return useQuery<EvalRunSummary[]>({
    queryKey: ["eval-runs", mockMode ? "mock" : "live"],
    staleTime: 30_000,
    queryFn: async () => {
      if (mockMode) {
        return getMockEvalRuns();
      }
      const res = await fetch("/api/eval/runs");
      if (!res.ok) {
        return [];
      }
      return (await res.json()) as EvalRunSummary[];
    },
  });
}

export async function startEvalRun(
  dataset: EvalDatasetId
): Promise<EvalRunSummary | null> {
  if (isMockModeEnabled()) {
    const base = getMockEvalRuns()[0];
    return {
      ...base,
      id: `run_mock_${Date.now().toString(36)}`,
      dataset,
      started_at: new Date().toISOString(),
    };
  }
  const res = await fetch("/api/eval/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ dataset }),
  });
  if (!res.ok) {
    return null;
  }
  return (await res.json()) as EvalRunSummary;
}
