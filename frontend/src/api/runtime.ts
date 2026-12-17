import { useQuery } from "@tanstack/react-query";
import { authHeaders, isMockModeEnabled, resolveWorkspaceId } from "@/api/ask";

export interface RuntimeSettings {
  app_env: string;
  auth_enabled: boolean;
  llm_provider: string;
  llm_model: string;
  llm_model_fast: string;
  num_candidates: number;
  query_timeout_s: number;
  row_limit: number;
  confidence_abstain: number;
  send_sample_values: boolean;
  insights_enabled: boolean;
  daily_question_quota: number;
  daily_llm_budget_usd: number;
}

export interface WorkspaceUsage {
  workspace_id: string;
  day: string;
  questions_used: number;
  questions_quota: number;
  llm_cost_usd: number;
  llm_budget_usd: number;
}

export interface ServerSourceCatalogItem {
  catalog_id: string;
  name: string;
  dialect: string;
}

export interface SourceTestResult {
  source_id: string;
  ok: boolean;
  is_readonly: boolean;
  status: string;
  reason: string;
}

export function useRuntimeSettings() {
  return useQuery<RuntimeSettings>({
    queryKey: ["runtime-settings"],
    staleTime: 60_000,
    queryFn: async () => {
      const res = await fetch("/api/runtime", { headers: authHeaders() });
      if (!res.ok) {
        throw new Error(`Failed to load runtime settings (${res.status}).`);
      }
      return (await res.json()) as RuntimeSettings;
    },
  });
}

export function useWorkspaceUsage() {
  const mockMode = isMockModeEnabled();
  return useQuery<WorkspaceUsage | null>({
    queryKey: ["workspace-usage", mockMode ? "mock" : "live"],
    enabled: !mockMode,
    staleTime: 30_000,
    queryFn: async () => {
      const workspaceId = await resolveWorkspaceId();
      if (!workspaceId) return null;
      const res = await fetch(
        `/api/usage?workspace_id=${encodeURIComponent(workspaceId)}`,
        { headers: authHeaders() }
      );
      if (!res.ok) {
        return null;
      }
      return (await res.json()) as WorkspaceUsage;
    },
  });
}

export async function listSourceCatalog(): Promise<ServerSourceCatalogItem[]> {
  try {
    const res = await fetch("/api/sources/catalog", { headers: authHeaders() });
    if (!res.ok) return [];
    const data = (await res.json()) as ServerSourceCatalogItem[];
    return Array.isArray(data) ? data : [];
  } catch {
    return [];
  }
}

export async function registerCatalogSource(catalogId: string): Promise<void> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/sources`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ catalog_id: catalogId }),
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Failed to register source (${res.status}).`);
  }
}

export async function testWorkspaceSource(
  sourceId: string
): Promise<SourceTestResult> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/sources/${encodeURIComponent(sourceId)}/test`,
    {
      method: "POST",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Source connection test failed (${res.status}).`);
  }
  return (await res.json()) as SourceTestResult;
}
