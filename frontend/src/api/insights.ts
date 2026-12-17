import { useQuery } from "@tanstack/react-query";
import { authHeaders, isMockModeEnabled, resolveWorkspaceId } from "@/api/ask";

export interface InsightItem {
  id: string;
  workspace_id: string;
  source_id: string;
  kind: string;
  title: string;
  summary: string;
  metric_value: number | null;
  evidence_sql: string;
  created_at: string;
}

export function useInsights() {
  const mockMode = isMockModeEnabled();
  return useQuery<InsightItem[]>({
    queryKey: ["insights", mockMode ? "mock" : "live"],
    queryFn: async () => {
      if (mockMode) {
        return [];
      }
      const workspaceId = await resolveWorkspaceId();
      if (!workspaceId) {
        return [];
      }
      const res = await fetch(
        `/api/insights?workspace_id=${encodeURIComponent(workspaceId)}`,
        { headers: authHeaders() }
      );
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { message?: string };
        throw new Error(errBody.message || `Failed to load insights (${res.status}).`);
      }
      const data = (await res.json()) as InsightItem[];
      return Array.isArray(data) ? data : [];
    },
  });
}

export async function generateInsights(sourceId: string): Promise<InsightItem[]> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }
  const params = new URLSearchParams({
    workspace_id: workspaceId,
    source_id: sourceId,
  });
  const res = await fetch(`/api/insights/generate?${params.toString()}`, {
    method: "POST",
    headers: authHeaders(),
  });
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Insight generation failed (${res.status}).`);
  }
  const data = (await res.json()) as InsightItem[];
  return Array.isArray(data) ? data : [];
}
