import { CheckCircle2, Circle, Loader2, X } from "lucide-react";
import { ASK_STAGES, type AskStageId } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

interface StageStepperProps {
  question: string;
  currentStage: AskStageId;
  onCancel: () => void;
}

export function StageStepper({
  question,
  currentStage,
  onCancel,
}: StageStepperProps) {
  const activeIdx = Math.max(
    0,
    ASK_STAGES.findIndex((s) => s.id === currentStage)
  );

  return (
    <div
      aria-live="polite"
      className="rounded-lg border border-border bg-surface p-5"
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-small text-text-muted">{question}</p>
          <p className="mt-1 text-lead font-semibold text-text">
            Analyzing your question…
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={onCancel}>
          <X className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
          <span>Cancel</span>
        </Button>
      </div>

      <ol
        aria-label="Query pipeline stages"
        className="mt-4 grid gap-2 sm:grid-cols-5"
      >
        {ASK_STAGES.map((stage, idx) => {
          const done = idx < activeIdx;
          const active = idx === activeIdx;
          return (
            <li
              key={stage.id}
              className={cn(
                "flex items-center gap-2 rounded-md border px-2.5 py-2 text-caption font-medium transition-colors duration-fast",
                done && "border-success/25 bg-success-soft text-success",
                active && "border-primary/30 bg-primary-soft text-primary",
                !done && !active && "border-border bg-surface-2/60 text-text-muted"
              )}
            >
              {done ? (
                <CheckCircle2 className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
              ) : active ? (
                <Loader2 className="h-4 w-4 shrink-0 animate-spin" strokeWidth={1.75} aria-hidden="true" />
              ) : (
                <Circle className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
              )}
              <span className="truncate">{stage.label}</span>
            </li>
          );
        })}
      </ol>

      <div className="mt-5 space-y-2.5">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-24 w-full" />
      </div>
    </div>
  );
}
