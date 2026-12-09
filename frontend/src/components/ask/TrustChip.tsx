import { CircleHelp, ShieldAlert, ShieldCheck, ShieldX } from "lucide-react";
import type { AskConfidence, AskStatus } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { formatPercent } from "@/lib/format";

interface TrustChipProps {
  confidence: AskConfidence | null;
  status?: AskStatus;
}

/**
 * Always renders icon + label + percentage (never color alone).
 * High 0.80-1.00 | Medium 0.50-0.79 | Low <0.50 | Abstained
 */
export function TrustChip({ confidence, status }: TrustChipProps) {
  if (status === "abstained") {
    return (
      <Badge variant="warning" className="bg-surface-2 text-warning">
        <CircleHelp className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
        <span>Abstained · Not enough certainty to answer</span>
      </Badge>
    );
  }

  if (!confidence) {
    return null;
  }

  const pct = formatPercent(confidence.score);

  if (confidence.score >= 0.8) {
    return (
      <Badge variant="success">
        <ShieldCheck className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
        <span>High {pct}</span>
      </Badge>
    );
  }

  if (confidence.score >= 0.5) {
    return (
      <Badge variant="warning">
        <ShieldAlert className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
        <span>Medium {pct} · Check before relying on it</span>
      </Badge>
    );
  }

  return (
    <Badge variant="danger">
      <ShieldX className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
      <span>Low {pct}</span>
    </Badge>
  );
}
