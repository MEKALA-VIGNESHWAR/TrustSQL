export interface HealthResponse {
  status: string;
  service: string;
  version: string;
}

export interface ApiError {
  code: string;
  message: string;
}

export async function fetchHealth(): Promise<HealthResponse> {
  const response = await fetch("/api/health");
  if (!response.ok) {
    throw new Error(`API health check failed (${response.status})`);
  }
  const data = (await response.json()) as HealthResponse;
  return data;
}
