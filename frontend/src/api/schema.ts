import { useQuery } from "@tanstack/react-query";
import {
  authHeaders,
  isMockModeEnabled,
  resolveConnectionId,
  resolveWorkspaceId,
} from "@/api/ask";
import type { SchemaResponse } from "@/api/types";

interface BackendColumn {
  name: string;
  data_type: string;
  nullable: boolean;
  is_primary_key: boolean;
  sample_values?: string[];
  description?: string;
}

interface BackendTable {
  name: string;
  schema_name?: string;
  row_count?: number;
  description?: string;
  columns: BackendColumn[];
}

interface BackendRelationship {
  from_table: string;
  from_column: string;
  to_table: string;
  to_column: string;
}

interface BackendSchemaDiscoveryResponse {
  source_id: string;
  tables: BackendTable[];
  relationships: BackendRelationship[];
}

export function useSchema(connectionId: string) {
  const mockMode = isMockModeEnabled();

  return useQuery<SchemaResponse | null>({
    queryKey: ["schema", connectionId, mockMode ? "mock" : "live"],
    staleTime: 5 * 60 * 1000,
    queryFn: async () => {
      if (!import.meta.env.PROD && mockMode) {
        const { getMockSchema } = await import("@/api/mock");
        return getMockSchema(connectionId);
      }
      const workspaceId = await resolveWorkspaceId();
      if (!workspaceId) {
        return null;
      }
      const sourceId = await resolveConnectionId(workspaceId, connectionId);
      const res = await fetch(
        `/api/workspaces/${encodeURIComponent(workspaceId)}/sources/${encodeURIComponent(sourceId)}/schema`,
        { headers: authHeaders() }
      );
      if (!res.ok) {
        return null;
      }
      const raw = (await res.json()) as BackendSchemaDiscoveryResponse;
      const fkByCol = new Map<string, string>();
      for (const rel of raw.relationships ?? []) {
        fkByCol.set(`${rel.from_table}.${rel.from_column}`, `${rel.to_table}.${rel.to_column}`);
      }
      return {
        connection_id: raw.source_id,
        is_illustrative: false,
        tables: (raw.tables ?? []).map((t) => ({
          name: t.name,
          friendly_name: t.name.replace(/_/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase()),
          row_estimate: t.row_count ?? 0,
          description:
            t.description || (t.schema_name ? `Schema: ${t.schema_name}` : ""),
          columns: (t.columns ?? []).map((c) => ({
            name: c.name,
            type: c.data_type,
            nullable: c.nullable,
            is_pk: c.is_primary_key,
            fk_target: fkByCol.get(`${t.name}.${c.name}`),
            description: c.description ?? "",
            sample_values: c.sample_values ?? [],
          })),
        })),
      };
    },
  });
}

export async function updateTableDescription(
  connectionId: string,
  tableName: string,
  description: string
): Promise<void> {
  if (isMockModeEnabled()) return;
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) throw new Error("No active workspace found.");
  const sourceId = await resolveConnectionId(workspaceId, connectionId);
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/sources/${encodeURIComponent(sourceId)}/schema/tables/${encodeURIComponent(tableName)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ description }),
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Failed to save description (${res.status}).`);
  }
}

export async function updateSchemaPrivacy(
  connectionId: string,
  sendSampleValues: boolean
): Promise<void> {
  if (isMockModeEnabled()) return;
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) throw new Error("No active workspace found.");
  const sourceId = await resolveConnectionId(workspaceId, connectionId);
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/sources/${encodeURIComponent(sourceId)}/schema/privacy`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ send_sample_values: sendSampleValues }),
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Failed to update privacy setting (${res.status}).`);
  }
}
