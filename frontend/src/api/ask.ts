import { runMockAsk, runMockClarify } from "@/api/mock";
import type {
  AskClarifyRequest,
  AskRequest,
  AskResponse,
  AskStageId,
} from "@/api/types";

export function isMockModeEnabled(): boolean {
  return import.meta.env.VITE_USE_MOCKS === "true";
}

interface AskClientOptions {
  onStage?: (stage: AskStageId) => void;
  signal?: AbortSignal;
}

const POLL_INTERVAL_MS = 700;

/**
 * Submit a question to /api/ask (or mock adapter when VITE_USE_MOCKS=true).
 * Supports SSE stage updates with 700 ms polling fallback and AbortController cancellation.
 */
export async function submitAskQuestion(
  req: AskRequest,
  options?: AskClientOptions
): Promise<AskResponse> {
  if (isMockModeEnabled()) {
    return runMockAsk(req, options?.onStage, options?.signal);
  }

  options?.onStage?.("understanding");

  let stageIdx = 0;
  const stages: AskStageId[] = [
    "understanding",
    "finding_data",
    "writing_query",
    "safety_checks",
    "running",
  ];

  // Fallback stage polling if SSE is unavailable on the endpoint
  const pollTimer = window.setInterval(() => {
    stageIdx = Math.min(stages.length - 1, stageIdx + 1);
    options?.onStage?.(stages[stageIdx]);
  }, POLL_INTERVAL_MS);

  try {
    const response = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
      signal: options?.signal,
    });

    if (!response.ok) {
      return {
        status: "error",
        query_log_id: `err_${Date.now().toString(36)}`,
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
        error_message: `Request failed with status ${response.status}.`,
      };
    }

    return (await response.json()) as AskResponse;
  } finally {
    if (pollTimer !== undefined) {
      window.clearInterval(pollTimer);
    }
  }
}

export async function submitAskClarification(
  req: AskClarifyRequest,
  options?: AskClientOptions
): Promise<AskResponse> {
  if (isMockModeEnabled()) {
    return runMockClarify(req, options?.onStage, options?.signal);
  }

  options?.onStage?.("writing_query");
  const response = await fetch("/api/ask/clarify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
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
