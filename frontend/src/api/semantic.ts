import { useQuery } from "@tanstack/react-query";
import { isMockModeEnabled } from "@/api/ask";
import { getMockSemanticLayer, runMockMetricTest } from "@/api/mock";
import type { MetricTestResult, SemanticLayerResponse } from "@/api/types";

export function useSemanticLayer(connectionId: string) {
  const mockMode = isMockModeEnabled();

  return useQuery<SemanticLayerResponse | null>({
    queryKey: ["semantic", connectionId, mockMode ? "mock" : "live"],
    staleTime: 60_000,
    queryFn: async () => {
      if (mockMode) {
        return getMockSemanticLayer(connectionId);
      }
      const res = await fetch(
        `/api/semantic/${encodeURIComponent(connectionId)}`
      );
      if (!res.ok) {
        return null;
      }
      return (await res.json()) as SemanticLayerResponse;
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
  const res = await fetch(
    `/api/semantic/${encodeURIComponent(connectionId)}/test`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sql_expression: sqlExpression, filters }),
    }
  );
  if (!res.ok) {
    throw new Error(`Metric test failed (${res.status})`);
  }
  return (await res.json()) as MetricTestResult;
}

export async function bootstrapSemanticDraft(
  connectionId: string
): Promise<SemanticLayerResponse | null> {
  if (isMockModeEnabled()) {
    return getMockSemanticLayer(connectionId);
  }
  const res = await fetch(
    `/api/semantic/${encodeURIComponent(connectionId)}/bootstrap`,
    { method: "POST" }
  );
  if (!res.ok) {
    return null;
  }
  return (await res.json()) as SemanticLayerResponse;
}
