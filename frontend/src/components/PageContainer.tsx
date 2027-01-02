import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface PageContainerProps {
  children: ReactNode;
  className?: string;
  /** Full-width mode — no max-width constraint */
  fluid?: boolean;
  /** Centered Ask thread width (820px) */
  narrow?: boolean;
}

export function PageContainer({
  children,
  className,
  fluid,
  narrow,
}: PageContainerProps) {
  return (
    <div
      className={cn(
        "w-full px-4 py-6 sm:px-6 lg:px-8",
        !fluid && !narrow && "mx-auto max-w-[1200px]",
        narrow && "mx-auto max-w-[820px]",
        className
      )}
    >
      {children}
    </div>
  );
}

interface PageHeadingProps {
  title: string;
  description: string;
  actions?: ReactNode;
  compact?: boolean;
}

export function PageHeading({
  title,
  description,
  actions,
  compact,
}: PageHeadingProps) {
  return (
    <div
      className={cn(
        "flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between",
        !compact && "mb-7 border-b border-border/70 pb-5"
      )}
    >
      <div>
        <h1 className="text-h1 font-semibold tracking-tight text-text">{title}</h1>
        <p className="mt-1.5 text-small text-text-muted">{description}</p>
      </div>
      {actions ? (
        <div className="flex flex-wrap items-center gap-2">{actions}</div>
      ) : null}
    </div>
  );
}
