import { useQuery } from "@tanstack/react-query";
import {
  authHeaders,
  isMockModeEnabled,
  resolveWorkspaceId,
} from "@/api/ask";
import type { AskStatus, ConfidenceLabel, OverviewData } from "@/api/types";

const EMPTY_OVERVIEW: OverviewData = {
  is_illustrative: false,
  pinned_kpis: [],
  needs_attention: [],
  recent_questions: [],
  overview_summary: {
    connected_sources: 0,
    total_tables: 0,
    total_records: 0,
    uploaded_datasets: 0,
  },
};

interface BackendHistoryItem {
  id: string;
  question: string;
  status: string;
  confidence_score?: number | null;
  confidence_label?: string | null;
  created_at: string;
}

interface BackendPin {
  id: string;
  query_log_id?: string | null;
  title: string;
  last_result?: {
    columns?: string[];
    rows?: Array<Record<string, unknown>>;
  };
}

export function useOverview() {
  const mockMode = isMockModeEnabled();

  return useQuery<OverviewData>({
    queryKey: ["overview", mockMode ? "mock" : "live"],
    staleTime: 30_000,
    queryFn: async () => {
      if (!import.meta.env.PROD && mockMode) {
        const { getMockOverviewData } = await import("@/api/mock");
        return getMockOverviewData();
      }
      const workspaceId = await resolveWorkspaceId();
      if (!workspaceId) {
        return EMPTY_OVERVIEW;
      }

      const [histRes, pinsRes, sourcesRes, datasetsRes] = await Promise.all([
        fetch(
          `/api/history?workspace_id=${encodeURIComponent(workspaceId)}&page=1&page_size=5`,
          { headers: authHeaders() }
        ),
        fetch(`/api/pins?workspace_id=${encodeURIComponent(workspaceId)}`, {
          headers: authHeaders(),
        }),
        fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}/sources`, {
          headers: authHeaders(),
        }),
        fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}/datasets`, {
          headers: authHeaders(),
        }),
      ]);

      const histItems: BackendHistoryItem[] = histRes.ok
        ? (((await histRes.json()) as { items?: BackendHistoryItem[] }).items ?? [])
        : [];
      const pins: BackendPin[] = pinsRes.ok
        ? ((await pinsRes.json()) as BackendPin[])
        : [];
      const sourcesList: Array<{ id: string }> = sourcesRes.ok
        ? ((await sourcesRes.json()) as Array<{ id: string }>)
        : [];
      const datasetsList: Array<{ row_count?: number; table_name?: string }> = datasetsRes.ok
        ? ((await datasetsRes.json()) as Array<{ row_count?: number; table_name?: string }>)
        : [];

      const totalRecords = datasetsList.reduce(
        (acc, d) => acc + (typeof d.row_count === "number" ? d.row_count : 0),
        0
      );
      const totalTables = datasetsList.reduce((acc, d) => {
        if (!d.table_name) return acc;
        return acc + d.table_name.split(",").filter(Boolean).length;
      }, 0);

      return {
        is_illustrative: false,
        pinned_kpis: pins.map((pin) => {
          const firstRow = pin.last_result?.rows?.[0];
          const firstVal = firstRow ? Object.values(firstRow)[0] : 0;
          const numericVal = typeof firstVal === "number" ? firstVal : Number(firstVal) || 0;
          return {
            id: pin.id,
            query_log_id: pin.query_log_id ?? pin.id,
            title: pin.title,
            value: numericVal,
            unit: "number",
            delta_pct: 0,
            sparkline: [],
            confidence: { score: 0.85, label: "high" },
            metric_label: "Pinned SQL",
          };
        }),
        needs_attention: histItems
          .filter((h) => h.status === "abstained" || (h.confidence_score ?? 1) < 0.5)
          .slice(0, 3)
          .map((h) => ({
            id: h.id,
            kind: "low_confidence",
            title: h.question,
            description: `Query finished with status "${h.status}". Review or verify SQL.`,
            action_label: "Inspect",
            action_path: "/history",
          })),
        recent_questions: histItems.map((h) => ({
          query_log_id: h.id,
          question: h.question,
          status: h.status as AskStatus,
          confidence:
            h.confidence_score !== undefined && h.confidence_score !== null
              ? {
                  score: h.confidence_score,
                  label: (h.confidence_label ?? "low") as ConfidenceLabel,
                }
              : null,
          created_at: h.created_at,
        })),
        overview_summary: {
          connected_sources: Array.isArray(sourcesList) ? sourcesList.length : 0,
          total_tables: totalTables,
          total_records: totalRecords,
          uploaded_datasets: Array.isArray(datasetsList) ? datasetsList.length : 0,
        },
      };
    },
  });
}
