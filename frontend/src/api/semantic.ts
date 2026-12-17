import { useQuery } from "@tanstack/react-query";
import {
  authHeaders,
  isMockModeEnabled,
  resolveConnectionId,
  resolveWorkspaceId,
} from "@/api/ask";
import { getMockSemanticLayer, runMockMetricTest } from "@/api/mock";
import type { MetricTestResult, SemanticLayerResponse } from "@/api/types";

interface BackendSemanticVersionResponse {
  source_id: string;
  version: number;
  status: string;
  created_at: string;
  definition: {
    metrics?: Array<{
      id: string;
      name: string;
      description?: string;
      synonyms?: string[];
      sql_expression: string;
      filters?: string[];
      status?: string;
    }>;
    dimensions?: Array<{
      id: string;
      name: string;
      table_name?: string;
      column_name?: string;
      synonyms?: string[];
      status?: string;
    }>;
    relationships?: Array<{
      id: string;
      from_table: string;
      from_column: string;
      to_table: string;
      to_column: string;
      cardinality?: string;
      status?: string;
    }>;
    glossary?: Array<{
      id: string;
      term: string;
      definition: string;
      default_sql?: string;
      status?: string;
    }>;
  };
}

interface BackendMetricTestResponse {
  valid: boolean;
  sql: string;
  sample_value?: string | null;
  execution_ms: number;
  reason?: string;
}

function mapApproval(raw?: string): "approved" | "ai_draft" {
  return raw === "confirmed" ? "approved" : "ai_draft";
}

function mapCardinality(raw?: string): "one-to-many" | "many-to-one" | "one-to-one" {
  if (raw === "one-to-many" || raw === "one_to_many") return "one-to-many";
  if (raw === "one-to-one" || raw === "one_to_one") return "one-to-one";
  return "many-to-one";
}

function mapSemanticResponse(
  raw: BackendSemanticVersionResponse
): SemanticLayerResponse {
  const def = raw.definition ?? {};
  const verStr = `v${raw.version}`;
  return {
    connection_id: raw.source_id,
    is_illustrative: false,
    metrics: (def.metrics ?? []).map((m) => ({
      id: m.id,
      name: m.name,
      description: m.description ?? "",
      synonyms: m.synonyms ?? [],
      sql_expression: m.sql_expression,
      filters: (m.filters ?? []).join(" AND "),
      status: mapApproval(m.status),
      version: verStr,
      versions: [
        {
          version: verStr,
          updated_at: raw.created_at,
          updated_by: raw.status,
          sql_expression: m.sql_expression,
          filters: (m.filters ?? []).join(" AND "),
          description: m.description ?? "",
        },
      ],
    })),
    dimensions: (def.dimensions ?? []).map((d) => ({
      id: d.id,
      name: d.name,
      column:
        d.table_name && d.column_name
          ? `${d.table_name}.${d.column_name}`
          : (d.column_name ?? ""),
      join_path: d.table_name ?? "",
      synonyms: d.synonyms ?? [],
      status: mapApproval(d.status),
    })),
    relationships: (def.relationships ?? []).map((r) => ({
      id: r.id,
      left_table: r.from_table,
      right_table: r.to_table,
      on_clause: `${r.from_table}.${r.from_column} = ${r.to_table}.${r.to_column}`,
      cardinality: mapCardinality(r.cardinality),
      status: mapApproval(r.status),
    })),
    glossary: (def.glossary ?? []).map((g) => ({
      id: g.id,
      term: g.term,
      definition: g.definition,
      sql_rule: g.default_sql ?? "",
      status: mapApproval(g.status),
    })),
  };
}

export function useSemanticLayer(connectionId: string) {
  const mockMode = isMockModeEnabled();

  return useQuery<SemanticLayerResponse | null>({
    queryKey: ["semantic", connectionId, mockMode ? "mock" : "live"],
    staleTime: 60_000,
    queryFn: async () => {
      if (mockMode) {
        return getMockSemanticLayer(connectionId);
      }
      const workspaceId = await resolveWorkspaceId();
      if (!workspaceId) {
        return null;
      }
      const sourceId = await resolveConnectionId(workspaceId, connectionId);
      const res = await fetch(
        `/api/workspaces/${encodeURIComponent(workspaceId)}/sources/${encodeURIComponent(sourceId)}/semantic`,
        { headers: authHeaders() }
      );
      if (!res.ok) {
        return null;
      }
      const raw = (await res.json()) as BackendSemanticVersionResponse;
      return mapSemanticResponse(raw);
    },
  });
}

export async function testSemanticMetric(
  connectionId: string,
  sqlExpression: string,
  filters: string
): Promise<MetricTestResult> {
  if (isMockModeEnabled()) {
    return runMockMetricTest(sqlExpression, filters);
  }
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace resolved for metric test.");
  }
  const sourceId = await resolveConnectionId(workspaceId, connectionId);
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/sources/${encodeURIComponent(sourceId)}/semantic/test-metric`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ sql_expression: sqlExpression, filters }),
    }
  );
  if (!res.ok) {
    throw new Error(`Metric test failed (${res.status})`);
  }
  const raw = (await res.json()) as BackendMetricTestResponse;
  if (!raw.valid) {
    throw new Error(raw.reason || "Metric SQL validation failed.");
  }
  return {
    sql: raw.sql,
    row_count: raw.sample_value !== undefined && raw.sample_value !== null ? 1 : 0,
    sample_value: raw.sample_value ?? "—",
    latency_ms: raw.execution_ms,
  };
}

export async function bootstrapSemanticDraft(
  connectionId: string
): Promise<SemanticLayerResponse | null> {
  if (isMockModeEnabled()) {
    return getMockSemanticLayer(connectionId);
  }
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    return null;
  }
  const sourceId = await resolveConnectionId(workspaceId, connectionId);
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/sources/${encodeURIComponent(sourceId)}/semantic/bootstrap`,
    {
      method: "POST",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    return null;
  }
  const raw = (await res.json()) as BackendSemanticVersionResponse;
  return mapSemanticResponse(raw);
}
