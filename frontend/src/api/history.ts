import { useQuery } from "@tanstack/react-query";
import { isMockModeEnabled } from "@/api/ask";
import { getMockHistory } from "@/api/mock";
import type { HistoryEntry } from "@/api/types";

export function useHistory() {
  const mockMode = isMockModeEnabled();

  return useQuery<HistoryEntry[]>({
    queryKey: ["history", mockMode ? "mock" : "live"],
    staleTime: 30_000,
    queryFn: async () => {
      if (mockMode) {
        return getMockHistory();
      }
      const res = await fetch("/api/history");
      if (!res.ok) {
        return [];
      }
      return (await res.json()) as HistoryEntry[];
    },
  });
}
