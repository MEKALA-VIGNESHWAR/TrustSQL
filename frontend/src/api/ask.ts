import type {
  AskClarifyRequest,
  AskRequest,
  AskResponse,
  AskStageId,
} from "@/api/types";

export function isMockModeEnabled(): boolean {
  if (import.meta.env.PROD) {
    return false;
  }
  return import.meta.env.VITE_USE_MOCKS === "true";
}

const WORKSPACE_CACHE_KEY = "trustsql-workspace-id";
const TOKEN_STORAGE_KEY = "trustsql-access-token";

/** Authorization header when a token has been stored by an auth flow. */
export function authHeaders(): Record<string, string> {
  try {
    const token = window.localStorage.getItem(TOKEN_STORAGE_KEY);
    return token ? { Authorization: `Bearer ${token}` } : {};
  } catch {
    return {};
  }
}

/**
 * Resolve the caller's workspace for live-mode requests.
 * Uses the cached id when present, otherwise lists workspaces via the API
 * (dev-mode fallback user works too) and caches the first one.
 * Returns null when no workspace can be resolved; callers then send the
 * request without workspace_id and surface the backend's structured error.
 */
export async function resolveWorkspaceId(): Promise<string | null> {
  try {
    const cached = window.localStorage.getItem(WORKSPACE_CACHE_KEY);
    if (cached) return cached;
  } catch {
    // storage unavailable — fall through to the API lookup
  }
  try {
    const response = await fetch("/api/workspaces", { headers: authHeaders() });
    if (!response.ok) return null;
    const workspaces = (await response.json()) as Array<{ id?: string }>;
    let firstId = Array.isArray(workspaces) ? workspaces[0]?.id : undefined;
    if (!firstId) {
      const createRes = await fetch("/api/workspaces", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify({ name: "Default Workspace" }),
      });
      if (createRes.ok) {
        const created = (await createRes.json()) as { id?: string };
        firstId = created?.id;
      }
    }
    if (firstId) {
      try {
        window.localStorage.setItem(WORKSPACE_CACHE_KEY, firstId);
      } catch {
        // non-fatal: resolution still succeeds for this request
      }
      return firstId;
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * Resolve a catalog connection id (e.g. "demo_shop" used by the UI) to the
 * registered source UUID the backend expects, via the workspace sources API.
 * Returns the requested id unchanged when it already matches a source id or
 * when resolution is unavailable (backend then returns its structured error).
 */
export interface WorkspaceSourceSummary {
  id: string;
  name: string;
  catalog_id: string;
  dialect: string;
  status: string;
}

export async function listWorkspaceSources(): Promise<WorkspaceSourceSummary[]> {
  if (isMockModeEnabled()) {
    return [
      {
        id: "demo_shop",
        name: "demo_shop",
        catalog_id: "demo_shop",
        dialect: "postgresql",
        status: "verified",
      },
    ];
  }
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) return [];
  try {
    const response = await fetch(`/api/workspaces/${workspaceId}/sources`, {
      headers: authHeaders(),
    });
    if (!response.ok) return [];
    const data = (await response.json()) as WorkspaceSourceSummary[];
    return Array.isArray(data) ? data : [];
  } catch {
    return [];
  }
}

export async function resolveConnectionId(
  workspaceId: string | null,
  requestedConnectionId: string
): Promise<string> {
  const cacheKey = `trustsql-source-id-for-${requestedConnectionId}`;
  try {
    const cached = window.localStorage.getItem(cacheKey);
    if (cached) return cached;
  } catch {
    // storage unavailable — fall through to the API lookup
  }
  if (!workspaceId) return requestedConnectionId;
  try {
    const response = await fetch(`/api/workspaces/${workspaceId}/sources`, {
      headers: authHeaders(),
    });
    if (!response.ok) return requestedConnectionId;
    const sources = (await response.json()) as Array<{
      id?: string;
      catalog_id?: string;
    }>;
    if (!Array.isArray(sources)) return requestedConnectionId;
    const match =
      sources.find((s) => s.id === requestedConnectionId) ??
      sources.find((s) => s.catalog_id === requestedConnectionId);
    if (match?.id) {
      try {
        window.localStorage.setItem(cacheKey, match.id);
      } catch {
        // non-fatal
      }
      return match.id;
    }
    if (requestedConnectionId === "demo_shop" && sources[0]?.id) {
      return sources[0].id;
    }
    return requestedConnectionId;
  } catch {
    return requestedConnectionId;
  }
}

interface AskClientOptions {
  onStage?: (stage: AskStageId) => void;
  onQueryCreated?: (queryLogId: string) => void;
  signal?: AbortSignal;
  pollIntervalMs?: number;
}

const VALID_ASK_STAGES: ReadonlySet<string> = new Set<AskStageId>([
  "understanding",
  "finding_data",
  "writing_query",
  "safety_checks",
  "running",
]);

function isAskStageId(value: unknown): value is AskStageId {
  return typeof value === "string" && VALID_ASK_STAGES.has(value);
}

function buildErrorResponse(
  queryLogId: string,
  errorCode: string,
  errorMessage: string
): AskResponse {
  return {
    status: "error",
    query_log_id: queryLogId,
    answer: null,
    sql: null,
    explanation: [],
    confidence: null,
    confidence_factors: [],
    assumptions: [],
    tables_used: [],
    clarification: null,
    warnings: [],
    timing: null,
    error_code: errorCode,
    error_message: errorMessage,
  };
}

function sleepWithAbort(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

/** Request server-side cancellation of a persisted Ask query and its BackgroundJob. */
export async function cancelAskQuestion(queryLogId: string): Promise<void> {
  if (!queryLogId || isMockModeEnabled()) return;
  try {
    await fetch(`/api/ask/${encodeURIComponent(queryLogId)}/cancel`, {
      method: "POST",
      headers: authHeaders(),
    });
  } catch {
    // Best-effort cancellation: local abort still completes even if network drops
  }
}

async function streamAskJobEvents(
  queryLogId: string,
  options?: AskClientOptions
): Promise<AskResponse | null> {
  const response = await fetch(
    `/api/ask/${encodeURIComponent(queryLogId)}/events`,
    {
      method: "GET",
      headers: {
        Accept: "text/event-stream",
        ...authHeaders(),
      },
      signal: options?.signal,
    }
  );
  if (!response.ok || !response.body) {
    return null;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? "";

      for (const frame of frames) {
        if (!frame.trim() || frame.startsWith(":")) continue;
        let eventName = "message";
        const dataLines: string[] = [];
        for (const rawLine of frame.split(/\r?\n/)) {
          if (rawLine.startsWith("event:")) {
            eventName = rawLine.slice(6).trim();
          } else if (rawLine.startsWith("data:")) {
            dataLines.push(rawLine.slice(5).trim());
          }
        }
        if (dataLines.length === 0) continue;
        const dataText = dataLines.join("\n");
        let parsed: Record<string, unknown>;
        try {
          parsed = JSON.parse(dataText) as Record<string, unknown>;
        } catch {
          continue;
        }

        if (eventName === "stage") {
          if (isAskStageId(parsed.stage)) {
            options?.onStage?.(parsed.stage);
          }
          continue;
        }

        if (
          eventName === "complete" ||
          eventName === "error" ||
          eventName === "cancelled"
        ) {
          const resp = parsed as unknown as AskResponse;
          if (eventName === "cancelled" && resp.status === "running") {
            return buildErrorResponse(
              queryLogId,
              "CANCELLED",
              "Query was cancelled by user."
            );
          }
          return resp;
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
  return null;
}

async function pollAskJobUntilDone(
  queryLogId: string,
  options?: AskClientOptions
): Promise<AskResponse> {
  const intervalMs = options?.pollIntervalMs ?? 300;
  const deadline = Date.now() + 180_000;

  while (Date.now() < deadline) {
    if (options?.signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    const response = await fetch(`/api/ask/${encodeURIComponent(queryLogId)}`, {
      method: "GET",
      headers: authHeaders(),
      signal: options?.signal,
    });
    if (!response.ok) {
      const errBody = (await response.json().catch(() => ({}))) as {
        code?: string;
        message?: string;
      };
      return buildErrorResponse(
        queryLogId,
        errBody.code || `HTTP_${response.status}`,
        errBody.message || `Failed to fetch query status (${response.status}).`
      );
    }
    const data = (await response.json()) as AskResponse;
    if (isAskStageId(data.current_stage)) {
      options?.onStage?.(data.current_stage);
    }
    if (data.status !== "running") {
      return data;
    }
    await sleepWithAbort(intervalMs, options?.signal);
  }

  return buildErrorResponse(
    queryLogId,
    "POLL_TIMEOUT",
    "Timed out waiting for the background query job to finish."
  );
}

export async function submitAskQuestion(
  req: AskRequest,
  options?: AskClientOptions
): Promise<AskResponse> {
  if (!import.meta.env.PROD && isMockModeEnabled()) {
    const { runMockAsk } = await import("@/api/mock");
    return runMockAsk(req, options?.onStage, options?.signal);
  }

  options?.onStage?.("understanding");

  const workspaceId = req.workspace_id ?? (await resolveWorkspaceId());
  const connectionId = await resolveConnectionId(workspaceId, req.connection_id);
  const response = await fetch("/api/ask/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({
      ...req,
      connection_id: connectionId,
      ...(workspaceId ? { workspace_id: workspaceId } : {}),
    }),
    signal: options?.signal,
  });

  if (!response.ok) {
    const errBody = (await response.json().catch(() => ({}))) as {
      code?: string;
      message?: string;
      request_id?: string;
    };
    return buildErrorResponse(
      errBody.request_id || `err_${Date.now().toString(36)}`,
      errBody.code || `HTTP_${response.status}`,
      errBody.message || `Request failed with status ${response.status}.`
    );
  }

  const jobInit = (await response.json()) as AskResponse;
  const queryLogId = jobInit.query_log_id;
  if (isAskStageId(jobInit.current_stage)) {
    options?.onStage?.(jobInit.current_stage);
  }
  if (queryLogId) {
    options?.onQueryCreated?.(queryLogId);
  }
  if (jobInit.status !== "running" || !queryLogId) {
    return jobInit;
  }

  let serverCancelSent = false;
  const onAbort = () => {
    if (!serverCancelSent) {
      serverCancelSent = true;
      void cancelAskQuestion(queryLogId);
    }
  };
  if (options?.signal?.aborted) {
    onAbort();
    throw new DOMException("Aborted", "AbortError");
  }
  options?.signal?.addEventListener("abort", onAbort, { once: true });

  try {
    try {
      const sseResult = await streamAskJobEvents(queryLogId, options);
      if (sseResult !== null) {
        return sseResult;
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        throw err;
      }
      // Fall back to polling if SSE stream fails or disconnects mid-flight
    }

    return await pollAskJobUntilDone(queryLogId, options);
  } finally {
    options?.signal?.removeEventListener("abort", onAbort);
  }
}

export async function submitAskClarification(
  req: AskClarifyRequest,
  options?: AskClientOptions
): Promise<AskResponse> {
  if (!import.meta.env.PROD && isMockModeEnabled()) {
    const { runMockClarify } = await import("@/api/mock");
    return runMockClarify(req, options?.onStage, options?.signal);
  }

  options?.onStage?.("writing_query");
  const workspaceId = req.workspace_id ?? (await resolveWorkspaceId());
  const response = await fetch("/api/ask/clarify", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(workspaceId ? { ...req, workspace_id: workspaceId } : req),
    signal: options?.signal,
  });

  if (!response.ok) {
    return {
      status: "error",
      query_log_id: req.query_log_id,
      answer: null,
      sql: null,
      explanation: [],
      confidence: null,
      confidence_factors: [],
      assumptions: [],
      tables_used: [],
      clarification: null,
      warnings: [],
      timing: null,
      error_code: `HTTP_${response.status}`,
      error_message: `Clarification failed with status ${response.status}.`,
    };
  }

  return (await response.json()) as AskResponse;
}

export async function downloadAskExport(
  queryId: string,
  format: "csv" | "xlsx" | "sql"
): Promise<void> {
  const res = await fetch(
    `/api/ask/${encodeURIComponent(queryId)}/export?format=${encodeURIComponent(format)}`,
    { headers: authHeaders() }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Export failed (${res.status}).`);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `trustsql_${queryId.slice(0, 12)}.${format}`;
  a.click();
  URL.revokeObjectURL(url);
}
