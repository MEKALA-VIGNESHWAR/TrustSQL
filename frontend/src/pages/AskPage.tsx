import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type KeyboardEvent,
} from "react";
import {
  ArrowUp,
  Database,
  Lock,
  Sparkles,
} from "lucide-react";
import { useParams } from "react-router-dom";
import {
  isMockModeEnabled,
  listWorkspaceSources,
  submitAskClarification,
  submitAskQuestion,
  type WorkspaceSourceSummary,
} from "@/api/ask";
import type { AskClarifyRequest, AskThreadItem } from "@/api/types";
import { AnswerCard } from "@/components/ask/AnswerCard";
import { PageContainer } from "@/components/PageContainer";
import { ErrorState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useHealth } from "@/hooks/useHealth";

const SUGGESTED_QUESTIONS = [
  "What was my revenue last month?",
  "Which category generates the highest revenue?",
  "Compare this month with last month.",
  "Which products have declining sales?",
];

interface AskPageProps {
  /** Override for tests simulating no confirmed data source */
  hasConfirmedSource?: boolean;
}

export function AskPage({ hasConfirmedSource = true }: AskPageProps) {
  const { queryId } = useParams();
  const health = useHealth();
  const { notify } = useToast();

  const [question, setQuestion] = useState("");
  const [thread, setThread] = useState<AskThreadItem[]>([]);
  const [sources, setSources] = useState<WorkspaceSourceSummary[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState("demo_shop");
  const controllersRef = useRef<Map<string, AbortController>>(new Map());
  const queryIdsRef = useRef<Map<string, string>>(new Map());
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const mockMode = isMockModeEnabled();
  const isBackendBlocking = !mockMode && health.isError;
  const composerDisabled = !hasConfirmedSource || isBackendBlocking;
  const activeSource = sources.find((s) => s.id === selectedSourceId) ?? sources[0];
  const activeSourceLabel = activeSource?.name ?? "demo_shop";

  useEffect(() => {
    if (mockMode) return;
    void listWorkspaceSources().then((items) => {
      setSources(items);
      if (items.length > 0) {
        setSelectedSourceId((prev) =>
          items.some((s) => s.id === prev) ? prev : items[0].id
        );
      }
    });
  }, [mockMode]);

  useEffect(() => {
    const controllers = controllersRef.current;
    return () => {
      for (const ctrl of controllers.values()) {
        ctrl.abort();
      }
      controllers.clear();
    };
  }, []);

  const autoResize = (el: HTMLTextAreaElement) => {
    el.style.height = "auto";
    // Max 6 lines (~144px)
    el.style.height = `${Math.min(el.scrollHeight, 144)}px`;
  };

  const handleTextChange = (event: ChangeEvent<HTMLTextAreaElement>) => {
    setQuestion(event.target.value);
    autoResize(event.target);
  };

  const runQuestion = async (rawQuestion: string) => {
    const trimmed = rawQuestion.trim();
    if (!trimmed) {
      notify("Enter a business question first.");
      return;
    }
    if (!hasConfirmedSource) {
      return;
    }

    const itemId = `item_${Date.now().toString(36)}`;
    const controller = new AbortController();
    controllersRef.current.set(itemId, controller);

    const pendingItem: AskThreadItem = {
      id: itemId,
      question: trimmed,
      connection_id: selectedSourceId,
      created_at: new Date().toISOString(),
      is_running: true,
      current_stage: "understanding",
    };

    setThread((prev) => [...prev, pendingItem]);
    setQuestion("");
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }

    const previousAnswered = [...thread]
      .reverse()
      .find(
        (t) =>
          t.connection_id === selectedSourceId &&
          t.response?.status === "answered" &&
          t.response.query_log_id
      );

    try {
      const response = await submitAskQuestion(
        {
          question: trimmed,
          connection_id: selectedSourceId,
          ...(previousAnswered?.response?.query_log_id
            ? { parent_query_id: previousAnswered.response.query_log_id }
            : {}),
        },
        {
          signal: controller.signal,
          onQueryCreated: (qid) => {
            queryIdsRef.current.set(itemId, qid);
          },
          onStage: (stage) => {
            setThread((prev) =>
              prev.map((item) =>
                item.id === itemId ? { ...item, current_stage: stage } : item
              )
            );
          },
        }
      );

      setThread((prev) =>
        prev.map((item) =>
          item.id === itemId
            ? { ...item, is_running: false, response }
            : item
        )
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setThread((prev) => prev.filter((item) => item.id !== itemId));
        return;
      }
      setThread((prev) =>
        prev.map((item) =>
          item.id === itemId
            ? {
                ...item,
                is_running: false,
                response: {
                  status: "error",
                  query_log_id: itemId,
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
                  error_code: "NETWORK_ERROR",
                  error_message:
                    "Could not reach the TrustSQL backend. Please check the service and retry.",
                },
              }
            : item
        )
      );
    } finally {
      controllersRef.current.delete(itemId);
      queryIdsRef.current.delete(itemId);
    }
  };

  const handleClarify = async (itemId: string, req: AskClarifyRequest) => {
    const controller = new AbortController();
    controllersRef.current.set(itemId, controller);

    setThread((prev) =>
      prev.map((item) =>
        item.id === itemId
          ? { ...item, is_running: true, current_stage: "writing_query" }
          : item
      )
    );

    try {
      const response = await submitAskClarification(req, {
        signal: controller.signal,
        onStage: (stage) => {
          setThread((prev) =>
            prev.map((item) =>
              item.id === itemId ? { ...item, current_stage: stage } : item
            )
          );
        },
      });
      setThread((prev) =>
        prev.map((item) =>
          item.id === itemId
            ? { ...item, is_running: false, response }
            : item
        )
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      notify("Clarification request failed.");
    } finally {
      controllersRef.current.delete(itemId);
      queryIdsRef.current.delete(itemId);
    }
  };

  const handleCancel = (itemId: string) => {
    controllersRef.current.get(itemId)?.abort();
    controllersRef.current.delete(itemId);
    queryIdsRef.current.delete(itemId);
    setThread((prev) => prev.filter((item) => item.id !== itemId));
    notify("Query cancelled.");
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (!composerDisabled && question.trim()) {
        void runQuestion(question);
      }
    }
  };

  return (
    <div className="flex min-h-[calc(100vh-112px)] flex-col sm:min-h-[calc(100vh-56px)]">
      <PageContainer narrow className="flex-1 pb-6">
        {!mockMode && health.isError ? (
          <div className="mb-4">
            <ErrorState
              message={health.error.message}
              onRetry={() => void health.refetch()}
            />
          </div>
        ) : null}

        {queryId ? (
          <div className="mb-4 rounded-md border border-border bg-surface-2 px-3 py-2 font-mono text-caption text-text-muted">
            Viewing query thread: {queryId}
          </div>
        ) : null}

        {thread.length === 0 ? (
          <section aria-label="Ask empty state" className="py-4 sm:py-10">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="primary">
                <Database className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                <span>{activeSourceLabel} (read-only)</span>
              </Badge>
              {sources.length > 1 ? (
                <select
                  aria-label="Select data source"
                  value={selectedSourceId}
                  onChange={(e) => setSelectedSourceId(e.target.value)}
                  className="h-7 rounded-md border border-border bg-surface px-2 text-caption text-text"
                >
                  {sources.map((src) => (
                    <option key={src.id} value={src.id}>
                      {src.name} ({src.dialect})
                    </option>
                  ))}
                </select>
              ) : null}
              <Badge variant="neutral">
                <Lock className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                <span>10s limit · 1,000 row cap</span>
              </Badge>
              {mockMode ? (
                <Badge variant="info">Illustrative data (mock mode)</Badge>
              ) : null}
            </div>

            <h1 className="mt-5 text-h1 font-semibold tracking-tight text-text sm:text-[32px] sm:leading-[40px]">
              Ask about your business
            </h1>
            <p className="mt-2 max-w-2xl text-lead text-text-muted">
              Get verified answers with plain-English explanations, charts, and
              calibrated confidence scores.
            </p>
            <p className="mt-2 text-caption text-text-muted">
              Data freshness: Ready for read-only queries on {activeSourceLabel}
            </p>

            <div className="mt-6">
              <div className="mb-2.5 flex items-center gap-1.5 text-caption font-semibold uppercase tracking-wider text-text-muted">
                <Sparkles className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span>Suggested questions</span>
              </div>
              <div className="flex flex-wrap gap-2">
                {SUGGESTED_QUESTIONS.map((item) => (
                  <button
                    key={item}
                    type="button"
                    onClick={() => {
                      setQuestion(item);
                      textareaRef.current?.focus();
                    }}
                    className="rounded-full border border-border/80 bg-surface px-3.5 py-1.5 text-small font-medium text-text transition-all duration-fast hover:-translate-y-0.5 hover:border-primary/50 hover:bg-primary-soft/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    {item}
                  </button>
                ))}
              </div>
            </div>
          </section>
        ) : (
          <div className="space-y-4">
            {thread.map((item) => (
              <AnswerCard
                key={item.id}
                item={item}
                onCancel={handleCancel}
                onRetry={(q) => void runQuestion(q)}
                onRephrase={(q) => {
                  setQuestion(q);
                  textareaRef.current?.focus();
                }}
                onClarify={(id, req) => void handleClarify(id, req)}
                onFeedback={(id, rating) => {
                  setThread((prev) =>
                    prev.map((t) =>
                      t.id === id ? { ...t, feedback: rating } : t
                    )
                  );
                  notify(
                    rating === "helpful"
                      ? "Marked helpful."
                      : "Feedback recorded.",
                    "success"
                  );
                }}
                onPin={(id) => {
                  setThread((prev) =>
                    prev.map((t) =>
                      t.id === id ? { ...t, pinned: !t.pinned } : t
                    )
                  );
                  notify("Updated Overview pins.", "success");
                }}
              />
            ))}
          </div>
        )}
      </PageContainer>

      {/* Fixed bottom composer (above MobileTabBar on <640px) */}
      <div className="sticky bottom-14 z-10 border-t border-border/70 bg-bg/90 px-4 py-3.5 backdrop-blur-md sm:bottom-0 sm:px-6 lg:px-8">
        <div className="mx-auto max-w-[820px]">
          {!hasConfirmedSource ? (
            <p
              role="status"
              className="mb-2 text-caption font-medium text-warning"
            >
              Connect and confirm a read-only data source in Data Sources before
              asking questions.
            </p>
          ) : null}

          <div className="flex items-end gap-2 rounded-xl border border-border bg-surface p-2.5 focus-within:border-primary focus-within:ring-2 focus-within:ring-ring/20">
            <label htmlFor="ask-question-input" className="sr-only">
              Business Question
            </label>
            <textarea
              ref={textareaRef}
              id="ask-question-input"
              rows={1}
              value={question}
              disabled={composerDisabled}
              onChange={handleTextChange}
              onKeyDown={handleKeyDown}
              placeholder={
                hasConfirmedSource
                  ? "Ask a question about revenue, orders, products, or customers…"
                  : "No confirmed data source connected"
              }
              className="max-h-[144px] min-h-[24px] flex-1 resize-none bg-transparent px-1.5 py-1 text-body text-text placeholder:text-text-muted focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
            />
            <Button
              type="button"
              size="icon"
              aria-label="Send question"
              disabled={composerDisabled || !question.trim()}
              onClick={() => void runQuestion(question)}
              className="h-9 w-9 shrink-0 rounded-md"
            >
              <ArrowUp className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            </Button>
          </div>
          <div className="mt-1.5 flex items-center justify-between px-1 text-caption text-text-muted">
            <span>Enter to send · Shift+Enter for a new line</span>
            <span>Read-only · {mockMode ? "Mock mode" : "Live API"}</span>
          </div>
        </div>
      </div>
    </div>
  );
}
