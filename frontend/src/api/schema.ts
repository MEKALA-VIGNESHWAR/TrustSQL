import { useQuery } from "@tanstack/react-query";
import { isMockModeEnabled } from "@/api/ask";
import { getMockSchema } from "@/api/mock";
import type { SchemaResponse } from "@/api/types";

export function useSchema(connectionId: string) {
  const mockMode = isMockModeEnabled();

  return useQuery<SchemaResponse | null>({
    queryKey: ["schema", connectionId, mockMode ? "mock" : "live"],
    staleTime: 5 * 60 * 1000,
    queryFn: async () => {
      if (mockMode) {
        return getMockSchema(connectionId);
      }
      const res = await fetch(`/api/schema/${encodeURIComponent(connectionId)}`);
      if (!res.ok) {
        return null;
      }
      return (await res.json()) as SchemaResponse;
    },
  });
}
