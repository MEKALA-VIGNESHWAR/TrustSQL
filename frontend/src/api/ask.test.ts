import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { submitAskQuestion } from "@/api/ask";
import type { AskResponse, AskStageId } from "@/api/types";

function makeSseResponse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

function makeAnsweredPayload(queryLogId: string): AskResponse {
  return {
    status: "answered",
    query_log_id: queryLogId,
    answer: {
      columns: ["total_revenue"],
      rows: [{ total_revenue: 12500 }],
      row_count: 1,
      truncated: false,
    },
    sql: "SELECT SUM(amount) AS total_revenue FROM orders",
    explanation: ["Summed order amounts."],
    confidence: { score: 0.94, label: "high" },
    confidence_factors: [],
    assumptions: [],
    tables_used: ["orders"],
    clarification: null,
    warnings: [],
    timing: { latency_ms: 120, tokens: 300, cost_usd: 0.002 },
  };
}

describe("Live durable Ask jobs client (POST /api/ask/jobs)", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.stubEnv("VITE_USE_MOCKS", "false");
    if (
      typeof window !== "undefined" &&
      typeof window.localStorage?.clear === "function"
    ) {
      window.localStorage.clear();
    }
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  it("submits via POST /api/ask/jobs, streams SSE stage events, and resolves answered result", async () => {
    const stages: AskStageId[] = [];
    const createdIds: string[] = [];
    const finalResp = makeAnsweredPayload("q-sse-1");

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/workspaces/ws-1/sources") {
        return new Response(JSON.stringify([{ id: "src-1", catalog_id: "demo_shop" }]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url === "/api/ask/jobs" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            status: "running",
            query_log_id: "q-sse-1",
            current_stage: "understanding",
          }),
          { status: 202, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url === "/api/ask/q-sse-1/events") {
        return makeSseResponse([
          `id: 1\nevent: stage\ndata: ${JSON.stringify({ stage: "finding_data", status: "running" })}\n\n`,
          `id: 2\nevent: stage\ndata: ${JSON.stringify({ stage: "writing_query", status: "running" })}\n\n`,
          `id: 3\nevent: complete\ndata: ${JSON.stringify(finalResp)}\n\n`,
        ]);
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    globalThis.fetch = fetchMock as typeof fetch;

    const result = await submitAskQuestion(
      { workspace_id: "ws-1", connection_id: "src-1", question: "Total revenue?" },
      {
        onStage: (s) => stages.push(s),
        onQueryCreated: (id) => createdIds.push(id),
      }
    );

    expect(createdIds).toEqual(["q-sse-1"]);
    expect(stages).toContain("understanding");
    expect(stages).toContain("finding_data");
    expect(stages).toContain("writing_query");
    expect(result.status).toBe("answered");
    expect(result.answer?.rows[0].total_revenue).toBe(12500);
    expect(
      fetchMock.mock.calls.some(([u, init]) => u === "/api/ask/jobs" && init?.method === "POST")
    ).toBe(true);
  });

  it("falls back to polling GET /api/ask/{id} when SSE closes early and handles abstained/blocked/error", async () => {
    let pollCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/workspaces/ws-1/sources") {
        return new Response(JSON.stringify([{ id: "src-1", catalog_id: "demo_shop" }]), {
          status: 200,
        });
      }
      if (url === "/api/ask/jobs" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            status: "running",
            query_log_id: "q-poll-1",
            current_stage: "understanding",
          }),
          { status: 202 }
        );
      }
      if (url === "/api/ask/q-poll-1/events") {
        // Simulate SSE failure -> client must seamlessly fall back to polling
        return new Response("unavailable", { status: 503 });
      }
      if (url === "/api/ask/q-poll-1") {
        pollCalls += 1;
        if (pollCalls === 1) {
          return new Response(
            JSON.stringify({
              status: "running",
              query_log_id: "q-poll-1",
              current_stage: "safety_checks",
            }),
            { status: 200 }
          );
        }
        return new Response(
          JSON.stringify({
            status: "blocked",
            query_log_id: "q-poll-1",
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
            blocked_reason_class: "Forbidden DDL/DML operation",
          }),
          { status: 200 }
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    globalThis.fetch = fetchMock as typeof fetch;

    const stages: AskStageId[] = [];
    const result = await submitAskQuestion(
      { workspace_id: "ws-1", connection_id: "src-1", question: "DROP TABLE orders" },
      { onStage: (s) => stages.push(s), pollIntervalMs: 5 }
    );

    expect(pollCalls).toBe(2);
    expect(stages).toContain("safety_checks");
    expect(result.status).toBe("blocked");
    expect(result.blocked_reason_class).toBe("Forbidden DDL/DML operation");
  });

  it("cancels the persisted BackgroundJob on the server when the browser signal aborts", async () => {
    const controller = new AbortController();
    let cancelCalled = false;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/workspaces/ws-1/sources") {
        return new Response(JSON.stringify([{ id: "src-1", catalog_id: "demo_shop" }]), {
          status: 200,
        });
      }
      if (url === "/api/ask/jobs" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            status: "running",
            query_log_id: "q-cancel-1",
            current_stage: "understanding",
          }),
          { status: 202 }
        );
      }
      if (url === "/api/ask/q-cancel-1/cancel" && init?.method === "POST") {
        cancelCalled = true;
        return new Response(
          JSON.stringify({
            query_log_id: "q-cancel-1",
            status: "error",
            cancelled: true,
          }),
          { status: 200 }
        );
      }
      if (url === "/api/ask/q-cancel-1/events") {
        // Trigger abort while SSE is open
        controller.abort();
        throw new DOMException("Aborted", "AbortError");
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    globalThis.fetch = fetchMock as typeof fetch;

    await expect(
      submitAskQuestion(
        { workspace_id: "ws-1", connection_id: "src-1", question: "Long query" },
        { signal: controller.signal }
      )
    ).rejects.toThrow("Aborted");

    expect(cancelCalled).toBe(true);
  });

  it("returns structured error response when POST /api/ask/jobs fails", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/workspaces/ws-1/sources") {
        return new Response(JSON.stringify([{ id: "src-1", catalog_id: "demo_shop" }]), {
          status: 200,
        });
      }
      if (url === "/api/ask/jobs" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            code: "QUOTA_EXCEEDED",
            message: "Daily question quota reached.",
            request_id: "req-999",
          }),
          { status: 429, headers: { "Content-Type": "application/json" } }
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    globalThis.fetch = fetchMock as typeof fetch;

    const result = await submitAskQuestion({
      workspace_id: "ws-1",
      connection_id: "src-1",
      question: "Total revenue?",
    });

    expect(result.status).toBe("error");
    expect(result.error_code).toBe("QUOTA_EXCEEDED");
    expect(result.error_message).toBe("Daily question quota reached.");
    expect(result.query_log_id).toBe("req-999");
  });

  it("handles server-emitted cancelled SSE terminal event", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/workspaces/ws-1/sources") {
        return new Response(JSON.stringify([{ id: "src-1", catalog_id: "demo_shop" }]), {
          status: 200,
        });
      }
      if (url === "/api/ask/jobs" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            status: "running",
            query_log_id: "q-srv-cancel",
            current_stage: "understanding",
          }),
          { status: 202 }
        );
      }
      if (url === "/api/ask/q-srv-cancel/events") {
        return makeSseResponse([
          `id: 1\nevent: cancelled\ndata: ${JSON.stringify({
            status: "error",
            query_log_id: "q-srv-cancel",
            error_code: "CANCELLED",
            error_message: "Query was cancelled by user.",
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
          })}\n\n`,
        ]);
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    globalThis.fetch = fetchMock as typeof fetch;

    const result = await submitAskQuestion({
      workspace_id: "ws-1",
      connection_id: "src-1",
      question: "Slow query",
    });

    expect(result.status).toBe("error");
    expect(result.error_code).toBe("CANCELLED");
  });
});
