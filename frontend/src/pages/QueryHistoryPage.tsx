import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  History,
  Search,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import { isMockModeEnabled } from "@/api/ask";
import { useHistory } from "@/api/history";
import type { HistoryEntry } from "@/api/types";
import { TrustChip } from "@/components/ask/TrustChip";
import { EmptyState } from "@/components/EmptyState";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatDateTime, formatDurationMs } from "@/lib/format";

interface QueryHistoryPageProps {
  mode: "history" | "saved";
}

export function QueryHistoryPage({ mode }: QueryHistoryPageProps) {
  const navigate = useNavigate();
  const { notify } = useToast();
  const historyQuery = useHistory();
  const mockMode = isMockModeEnabled();

  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [ratingFilter, setRatingFilter] = useState<"all" | "down">("all");

  useEffect(() => {
    if (historyQuery.data) {
      setEntries(historyQuery.data);
    }
  }, [historyQuery.data]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return entries.filter((item) => {
      if (mode === "saved" && !item.verified) {
        return false;
      }
      if (statusFilter !== "all" && item.status !== statusFilter) {
        return false;
      }
      if (ratingFilter === "down" && item.rating !== "down") {
        return false;
      }
      if (q && !item.question.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [entries, mode, search, statusFilter, ratingFilter]);

  const toggleVerified = (id: string) => {
    setEntries((prev) =>
      prev.map((e) =>
        e.query_log_id === id ? { ...e, verified: !e.verified } : e
      )
    );
    notify("Updated verified example status.", "success");
  };

  return (
    <PageContainer>
      <PageHeading
        title={mode === "saved" ? "Saved Queries" : "Query History"}
        description="Search past questions, filter failures, inspect confidence scores, and mark verified examples."
        actions={mockMode ? <Badge variant="info">Illustrative data</Badge> : undefined}
      />

      {/* Filters bar */}
      <div className="mb-4 flex flex-col gap-2.5 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search
            className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-text-muted"
            aria-hidden="true"
          />
          <Input
            aria-label="Search questions"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search past questions..."
            className="pl-8"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="h-9 rounded-md border border-border bg-surface px-3 text-caption font-medium text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <option value="all">All statuses</option>
            <option value="answered">Answered</option>
            <option value="needs_clarification">Clarified</option>
            <option value="abstained">Abstained</option>
            <option value="blocked">Blocked</option>
            <option value="error">Error</option>
          </select>

          <Button
            type="button"
            variant={ratingFilter === "down" ? "danger" : "outline"}
            size="sm"
            onClick={() =>
              setRatingFilter((prev) => (prev === "down" ? "all" : "down"))
            }
          >
            <ThumbsDown className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Thumbs down</span>
          </Button>
        </div>
      </div>

      {historyQuery.isLoading ? (
        <LoadingState label="Loading query history..." className="mb-4" />
      ) : null}

      {filtered.length === 0 ? (
        <EmptyState
          icon={<History className="h-5 w-5" aria-hidden="true" />}
          title="No query history matching filters"
          description="Questions asked via Ask TrustSQL will be logged with status, confidence, latency, and rating once GET /api/history is active."
          action={
            <Button variant="outline" onClick={() => navigate("/ask")}>
              Go to Ask TrustSQL
            </Button>
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border bg-surface">
          <table className="w-full border-collapse text-left text-small">
            <caption className="sr-only">Past business questions</caption>
            <thead>
              <tr className="border-b border-border bg-surface-2 text-caption font-semibold text-text-muted">
                <th scope="col" className="px-4 py-2.5">Question</th>
                <th scope="col" className="px-4 py-2.5">Status</th>
                <th scope="col" className="px-4 py-2.5">Confidence</th>
                <th scope="col" className="px-4 py-2.5 text-right">Latency</th>
                <th scope="col" className="px-4 py-2.5">Rating</th>
                <th scope="col" className="px-4 py-2.5 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {filtered.map((entry) => (
                <tr key={entry.query_log_id} className="hover:bg-surface-2/40">
                  <td className="px-4 py-3">
                    <button
                      type="button"
                      onClick={() => navigate(`/ask/${entry.query_log_id}`)}
                      className="text-left font-medium text-text hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      {entry.question}
                    </button>
                    <div className="mt-0.5 text-caption tabular-nums text-text-muted">
                      {formatDateTime(entry.created_at)}
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <Badge
                      variant={
                        entry.status === "blocked"
                          ? "danger"
                          : entry.status === "answered"
                          ? "success"
                          : "neutral"
                      }
                    >
                      {entry.status}
                    </Badge>
                  </td>
                  <td className="px-4 py-3">
                    <TrustChip
                      confidence={entry.confidence}
                      status={entry.status}
                    />
                  </td>
                  <td className="px-4 py-3 text-right font-mono text-caption tabular-nums text-text-muted">
                    {formatDurationMs(entry.latency_ms)}
                  </td>
                  <td className="px-4 py-3">
                    {entry.rating === "up" ? (
                      <ThumbsUp
                        className="h-4 w-4 text-success"
                        aria-label="Helpful"
                      />
                    ) : entry.rating === "down" ? (
                      <ThumbsDown
                        className="h-4 w-4 text-danger"
                        aria-label="Not right"
                      />
                    ) : (
                      <span className="text-caption text-text-muted">—</span>
                    )}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <Button
                      variant={entry.verified ? "secondary" : "outline"}
                      size="sm"
                      onClick={() => toggleVerified(entry.query_log_id)}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>
                        {entry.verified
                          ? "Verified example"
                          : "Mark as verified example"}
                      </span>
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </PageContainer>
  );
}
