import { Activity, AlertTriangle, CheckCircle2 } from "lucide-react";
import { StatusBadge } from "@/components/ui/badge";
import { useHealth } from "@/hooks/useHealth";

export function ConnectionStatus() {
  const health = useHealth();

  if (health.isLoading) {
    return (
      <div role="status" aria-live="polite">
        <StatusBadge variant="neutral">
          <Activity className="h-3.5 w-3.5" aria-hidden="true" />
          <span>API: Checking...</span>
        </StatusBadge>
      </div>
    );
  }

  if (health.isError) {
    return (
      <div role="status" aria-live="polite">
        <StatusBadge variant="danger">
          <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
          <span>API: Offline</span>
        </StatusBadge>
      </div>
    );
  }

  if (!health.data) {
    return (
      <div role="status" aria-live="polite">
        <StatusBadge variant="warning">
          <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
          <span>API: Unknown</span>
        </StatusBadge>
      </div>
    );
  }

  return (
    <div role="status" aria-live="polite">
      <StatusBadge variant="success">
        <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
        <span>API: {health.data.status}</span>
      </StatusBadge>
    </div>
  );
}
