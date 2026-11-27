import { Button } from "@/components/ui/button";
import { type NavSection } from "@/components/Layout";
import { useHealth } from "@/hooks/useHealth";

interface HomePageProps {
  section: NavSection;
}

export function HomePage({ section }: HomePageProps) {
  const health = useHealth();

  if (health.isLoading) {
    return (
      <div className="rounded-xl border bg-card p-6 text-sm text-muted-foreground">
        Checking backend service status...
      </div>
    );
  }

  if (health.isError) {
    return (
      <div
        role="alert"
        className="flex items-center justify-between rounded-xl border border-red-300 bg-red-50 p-6 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300"
      >
        <div>
          <p className="font-semibold">Backend unavailable</p>
          <p className="mt-1">{health.error.message}</p>
        </div>
        <Button variant="outline" size="sm" onClick={() => void health.refetch()}>
          Retry
        </Button>
      </div>
    );
  }

  if (!health.data) {
    return (
      <div className="rounded-xl border bg-card p-6 text-sm text-muted-foreground">
        No health status data available.
      </div>
    );
  }

  return (
    <section className="space-y-4">
      <div className="rounded-xl border bg-card p-6">
        <h2 className="text-base font-semibold">
          {section} — Phase 0 Foundation Shell
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Connected to <span className="font-mono">{health.data.service}</span>{" "}
          (v{health.data.version}, status: {health.data.status}).
        </p>
      </div>
    </section>
  );
}
