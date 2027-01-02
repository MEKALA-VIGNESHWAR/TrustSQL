import { useQuery } from "@tanstack/react-query";
import {
  authHeaders,
  isMockModeEnabled,
  resolveWorkspaceId,
} from "@/api/ask";
import type { AskStatus, ConfidenceLabel, HistoryEntry } from "@/api/types";

interface BackendHistoryItem {
  id: string;
  question: string;
  status: string;
  final_sql?: string | null;
  confidence_score?: number | null;
  confidence_label?: string | null;
  latency_ms: number;
  created_at: string;
}

interface BackendHistoryResponse {
  items: BackendHistoryItem[];
}

export function useHistory() {
  const mockMode = isMockModeEnabled();

  return useQuery<HistoryEntry[]>({
    queryKey: ["history", mockMode ? "mock" : "live"],
    staleTime: 30_000,
    queryFn: async () => {
      if (!import.meta.env.PROD && mockMode) {
        const { getMockHistory } = await import("@/api/mock");
        return getMockHistory();
      }
      const workspaceId = await resolveWorkspaceId();
      if (!workspaceId) {
        return [];
      }
      const res = await fetch(
        `/api/history?workspace_id=${encodeURIComponent(workspaceId)}&page=1&page_size=50`,
        { headers: authHeaders() }
      );
      if (!res.ok) {
        return [];
      }
      const raw = (await res.json()) as BackendHistoryResponse;
      return (raw.items ?? []).map((item) => ({
        query_log_id: item.id,
        question: item.question,
        final_sql: item.final_sql ?? null,
        status: item.status as AskStatus,
        confidence:
          item.confidence_score !== undefined && item.confidence_score !== null
            ? {
                score: item.confidence_score,
                label: (item.confidence_label ?? "low") as ConfidenceLabel,
              }
            : null,
        latency_ms: item.latency_ms,
        rating: null,
        verified: false,
        created_at: item.created_at,
      }));
    },
  });
}
