import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { fetchHealth, type HealthResponse } from "@/api/health";

export function useHealth(): UseQueryResult<HealthResponse, Error> {
  return useQuery<HealthResponse, Error>({
    queryKey: ["health"],
    queryFn: fetchHealth,
    retry: false,
  });
}
