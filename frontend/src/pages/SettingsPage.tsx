import { Monitor, Moon, Shield, Sun } from "lucide-react";
import { useRuntimeSettings, useWorkspaceUsage } from "@/api/runtime";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { ThemeMode } from "@/lib/theme";

interface SettingsPageProps {
  dark: boolean;
  themeMode: ThemeMode;
  onSelectThemeMode: (mode: ThemeMode) => void;
  onToggleTheme: () => void;
}

export function SettingsPage({
  dark,
  themeMode,
  onSelectThemeMode,
  onToggleTheme,
}: SettingsPageProps) {
  const runtime = useRuntimeSettings();
  const usage = useWorkspaceUsage();
  const cfg = runtime.data;

  return (
    <PageContainer>
      <PageHeading
        title="Settings"
        description="Manage workspace appearance, locale & currency formatting, and runtime safety limits."
      />

      <div className="grid gap-4 md:grid-cols-2">
        <div className="rounded-lg border border-border bg-surface p-5">
          <h2 className="text-h3 font-semibold text-text">Appearance</h2>
          <p className="mt-1 text-small text-text-muted">
            Choose system, light, or dark theme across the workspace.
          </p>
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
            <span className="text-small font-medium text-text">
              Active: {dark ? "Dark" : "Light"} ({themeMode})
            </span>
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Theme mode">
              <Button
                variant={themeMode === "system" ? "default" : "outline"}
                size="sm"
                onClick={() => onSelectThemeMode("system")}
              >
                <Monitor className="h-3.5 w-3.5" aria-hidden="true" />
                <span>System</span>
              </Button>
              <Button
                variant={themeMode === "light" ? "default" : "outline"}
                size="sm"
                onClick={() => onSelectThemeMode("light")}
              >
                <Sun className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Light</span>
              </Button>
              <Button
                variant={themeMode === "dark" ? "default" : "outline"}
                size="sm"
                onClick={() => onSelectThemeMode("dark")}
              >
                <Moon className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Dark</span>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={onToggleTheme}
                aria-label="Quick toggle theme"
              >
                Switch
              </Button>
            </div>
          </div>
        </div>

        <div className="rounded-lg border border-border bg-surface p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-h3 font-semibold text-text">
              Locale &amp; Execution Guardrails
            </h2>
            <Badge variant="neutral">en-IN · INR (₹)</Badge>
          </div>
          <p className="mt-1 text-small text-text-muted">
            Controlled via backend environment variables and workspace defaults.
          </p>
          <dl className="mt-4 space-y-2 text-small">
            <div className="flex items-center justify-between">
              <dt className="flex items-center gap-1.5 text-text-muted">
                <Shield className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span>Candidates per query</span>
              </dt>
              <dd className="font-mono text-caption tabular-nums text-text">
                {cfg ? cfg.num_candidates : "3"}
              </dd>
            </div>
            <div className="flex items-center justify-between">
              <dt className="flex items-center gap-1.5 text-text-muted">
                <Shield className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span>Statement timeout / Row cap</span>
              </dt>
              <dd className="font-mono text-caption tabular-nums text-text">
                {cfg ? `${cfg.query_timeout_s}s / ${cfg.row_limit.toLocaleString()} rows` : "10s / 1,000 rows"}
              </dd>
            </div>
            <div className="flex items-center justify-between">
              <dt className="flex items-center gap-1.5 text-text-muted">
                <Shield className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span>Abstain threshold</span>
              </dt>
              <dd className="font-mono text-caption tabular-nums text-text">
                {cfg ? cfg.confidence_abstain : "0.35"}
              </dd>
            </div>
            {cfg ? (
              <div className="flex items-center justify-between">
                <dt className="flex items-center gap-1.5 text-text-muted">
                  <Shield className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                  <span>LLM provider / model</span>
                </dt>
                <dd className="font-mono text-caption text-text">
                  {cfg.llm_provider} · {cfg.llm_model}
                </dd>
              </div>
            ) : null}
            {usage.data ? (
              <div className="flex items-center justify-between">
                <dt className="flex items-center gap-1.5 text-text-muted">
                  <Shield className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                  <span>Daily usage</span>
                </dt>
                <dd className="font-mono text-caption tabular-nums text-text">
                  {usage.data.questions_used}/{usage.data.questions_quota} questions · $
                  {usage.data.llm_cost_usd.toFixed(4)}/${usage.data.llm_budget_usd.toFixed(2)}
                </dd>
              </div>
            ) : null}
          </dl>
        </div>
      </div>
    </PageContainer>
  );
}
