import { useQuery } from "@tanstack/react-query";
import { isMockModeEnabled } from "@/api/ask";
import { getMockOverviewData } from "@/api/mock";
import type { OverviewData } from "@/api/types";

const EMPTY_OVERVIEW: OverviewData = {
  is_illustrative: false,
  pinned_kpis: [],
  needs_attention: [],
  recent_questions: [],
};

export function useOverview() {
  const mockMode = isMockModeEnabled();

  return useQuery<OverviewData>({
    queryKey: ["overview", mockMode ? "mock" : "live"],
    staleTime: 30_000,
    queryFn: async () => {
      if (mockMode) {
        return getMockOverviewData();
      }
      // Overview aggregation endpoint connects when /api/history & pinned KPIs are active
      return EMPTY_OVERVIEW;
    },
  });
}
