import { useQuery } from "@tanstack/react-query";
import {
  authHeaders,
  isMockModeEnabled,
  resolveConnectionId,
  resolveWorkspaceId,
} from "@/api/ask";
import type { MetricTestResult, SemanticLayerResponse } from "@/api/types";

interface BackendSemanticVersionResponse {
  source_id: string;
  version: number;
  status: string;
  created_at: string;
  layer?: {
    metrics?: Array<{
      id: string;
      name: string;
      description?: string;
      synonyms?: string[];
      sql_expression: string;
      table_name?: string;
      filters?: string | string[];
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
      id?: string;
      from_table: string;
      from_column: string;
      to_table: string;
      to_column: string;
      origin?: string;
      cardinality?: string;
      status?: string;
    }>;
    glossary?: Array<{
      id?: string;
      term: string;
      definition: string;
      maps_to?: string;
      default_sql?: string;
      synonyms?: string[];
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

function formatFilters(raw?: string | string[]): string {
  if (Array.isArray(raw)) return raw.join(" AND ");
  return raw ?? "";
}

function mapSemanticResponse(
  raw: BackendSemanticVersionResponse
): SemanticLayerResponse {
  const def = raw.layer ?? {};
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
      filters: formatFilters(m.filters),
      status: mapApproval(m.status),
      version: verStr,
      versions: [
        {
          version: verStr,
          updated_at: raw.created_at,
          updated_by: raw.status,
          sql_expression: m.sql_expression,
          filters: formatFilters(m.filters),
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
    relationships: (def.relationships ?? []).map((r, idx) => ({
      id: r.id ?? `${r.from_table}.${r.from_column}->${r.to_table}.${r.to_column}#${idx}`,
      left_table: r.from_table,
      right_table: r.to_table,
      on_clause: `${r.from_table}.${r.from_column} = ${r.to_table}.${r.to_column}`,
      cardinality: mapCardinality(r.cardinality),
      status: mapApproval(r.status),
    })),
    glossary: (def.glossary ?? []).map((g, idx) => ({
      id: g.id ?? `glossary_${idx}`,
      term: g.term,
      definition: g.definition,
      sql_rule: g.default_sql ?? g.maps_to ?? "",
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
      if (!import.meta.env.PROD && mockMode) {
        const { getMockSemanticLayer } = await import("@/api/mock");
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
  if (!import.meta.env.PROD && isMockModeEnabled()) {
    const { runMockMetricTest } = await import("@/api/mock");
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
  if (!import.meta.env.PROD && isMockModeEnabled()) {
    const { getMockSemanticLayer } = await import("@/api/mock");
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

export async function saveSemanticLayer(
  connectionId: string,
  layer: SemanticLayerResponse
): Promise<SemanticLayerResponse> {
  if (isMockModeEnabled()) {
    return layer;
  }
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace resolved for saving semantic layer.");
  }
  const sourceId = await resolveConnectionId(workspaceId, connectionId);
  const payload = {
    metrics: layer.metrics.map((m) => ({
      id: m.id,
      name: m.name,
      description: m.description,
      sql_expression: m.sql_expression,
      table_name: "",
      filters: m.filters,
      synonyms: m.synonyms,
      status: m.status === "approved" ? "confirmed" : "needs_review",
    })),
    dimensions: layer.dimensions.map((d) => {
      const [tbl = "", col = d.column] = d.column.includes(".")
        ? d.column.split(".", 2)
        : [d.join_path, d.column];
      return {
        id: d.id,
        name: d.name,
        table_name: tbl,
        column_name: col,
        synonyms: d.synonyms,
        status: d.status === "approved" ? "confirmed" : "needs_review",
      };
    }),
    relationships: layer.relationships.map((r) => {
      const [leftSide = "", rightSide = ""] = r.on_clause.split("=").map((s) => s.trim());
      const [fromTable = r.left_table, fromCol = "id"] = leftSide.split(".");
      const [toTable = r.right_table, toCol = "id"] = rightSide.split(".");
      return {
        from_table: fromTable,
        from_column: fromCol,
        to_table: toTable,
        to_column: toCol,
        origin: "manual",
        status: r.status === "approved" ? "confirmed" : "needs_review",
      };
    }),
    glossary: layer.glossary.map((g) => ({
      term: g.term,
      definition: g.definition,
      maps_to: g.sql_rule,
      synonyms: [],
      status: g.status === "approved" ? "confirmed" : "needs_review",
    })),
  };

  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/sources/${encodeURIComponent(sourceId)}/semantic`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(payload),
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Failed to save semantic layer (${res.status}).`);
  }
  const raw = (await res.json()) as BackendSemanticVersionResponse;
  return mapSemanticResponse(raw);
}
