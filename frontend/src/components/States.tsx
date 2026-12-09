import type { ReactNode } from "react";
import { AlertCircle, Loader2, RefreshCw } from "lucide-react";
import { EmptyState } from "@/components/EmptyState";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export { EmptyState };

interface LoadingStateProps {
  label?: string;
  className?: string;
}

export function LoadingState({
  label = "Loading...",
  className,
}: LoadingStateProps) {
  return (
    <div
      className={cn(
        "flex items-center gap-2.5 rounded-md border border-border bg-surface px-4 py-3 text-small text-text-muted",
        className
      )}
    >
      <Loader2
        className="h-4 w-4 animate-spin text-primary"
        strokeWidth={1.75}
        aria-hidden="true"
      />
      <span>{label}</span>
    </div>
  );
}

interface ErrorStateProps {
  title?: string;
  message: string;
  onRetry?: () => void;
  children?: ReactNode;
}

export function ErrorState({
  title = "Backend unavailable",
  message,
  onRetry,
  children,
}: ErrorStateProps) {
  return (
    <div
      role="alert"
      className="flex flex-col gap-3 rounded-lg border border-danger/30 bg-danger-soft px-4 py-3.5 text-body sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="flex items-start gap-2.5">
        <AlertCircle
          className="mt-0.5 h-4 w-4 shrink-0 text-danger"
          strokeWidth={1.75}
          aria-hidden="true"
        />
        <div>
          <p className="font-semibold text-text">{title}</p>
          <p className="mt-0.5 text-caption text-text-muted">{message}</p>
          {children}
        </div>
      </div>
      {onRetry ? (
        <Button variant="outline" size="sm" onClick={onRetry}>
          <RefreshCw
            className="h-3.5 w-3.5"
            strokeWidth={1.75}
            aria-hidden="true"
          />
          Retry
        </Button>
      ) : null}
    </div>
  );
}
