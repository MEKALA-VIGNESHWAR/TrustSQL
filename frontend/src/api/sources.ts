import { authHeaders, resolveWorkspaceId } from "@/api/ask";

export interface CatalogSourceItem {
  id: string;
  name: string;
  dialect: string;
}

export interface DataSourceRecord {
  id: string;
  workspace_id: string;
  catalog_id: string;
  name: string;
  dialect: string;
  status: string;
  schema_version_hash: string;
  allow_sample_values: boolean;
  created_at: string;
}

export interface DataSourceTestResult {
  ok: boolean;
  is_readonly: boolean;
  dialect: string;
  message: string;
}

async function parseError(res: Response, fallback: string): Promise<Error> {
  const body = (await res.json().catch(() => ({}))) as { message?: string };
  return new Error(body.message || `${fallback} (${res.status})`);
}

export async function listCatalogSources(): Promise<CatalogSourceItem[]> {
  const res = await fetch("/api/sources/catalog", { headers: authHeaders() });
  if (!res.ok) {
    throw await parseError(res, "Failed to load source catalog");
  }
  return (await res.json()) as CatalogSourceItem[];
}

export async function listSources(
  workspaceId?: string
): Promise<DataSourceRecord[]> {
  const wsId = workspaceId ?? (await resolveWorkspaceId());
  if (!wsId) return [];
  const res = await fetch(`/api/workspaces/${encodeURIComponent(wsId)}/sources`, {
    headers: authHeaders(),
  });
  if (!res.ok) {
    throw await parseError(res, "Failed to list data sources");
  }
  return (await res.json()) as DataSourceRecord[];
}

export async function registerSource(
  catalogId: string,
  name?: string,
  workspaceId?: string
): Promise<DataSourceRecord> {
  const wsId = workspaceId ?? (await resolveWorkspaceId());
  if (!wsId) throw new Error("No active workspace available.");
  const res = await fetch(`/api/workspaces/${encodeURIComponent(wsId)}/sources`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ catalog_id: catalogId, ...(name ? { name } : {}) }),
  });
  if (!res.ok) {
    throw await parseError(res, "Failed to register data source");
  }
  return (await res.json()) as DataSourceRecord;
}

export async function testSourceConnection(
  sourceId: string,
  workspaceId?: string
): Promise<DataSourceTestResult> {
  const wsId = workspaceId ?? (await resolveWorkspaceId());
  if (!wsId) throw new Error("No active workspace available.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/sources/${encodeURIComponent(sourceId)}/test`,
    { method: "POST", headers: authHeaders() }
  );
  if (!res.ok) {
    throw await parseError(res, "Failed to test data source");
  }
  return (await res.json()) as DataSourceTestResult;
}

export async function deleteSource(
  sourceId: string,
  workspaceId?: string
): Promise<void> {
  const wsId = workspaceId ?? (await resolveWorkspaceId());
  if (!wsId) throw new Error("No active workspace available.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(wsId)}/sources/${encodeURIComponent(sourceId)}`,
    { method: "DELETE", headers: authHeaders() }
  );
  if (!res.ok) {
    throw await parseError(res, "Failed to delete data source");
  }
}
