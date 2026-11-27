import { useState, type ReactNode } from "react";
import {
  Activity,
  BarChart3,
  BookOpen,
  Database,
  History,
  MessageSquare,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  Sun,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { useHealth } from "@/hooks/useHealth";
import { cn } from "@/lib/utils";

export type NavSection =
  | "Ask"
  | "Schema"
  | "Semantic Layer"
  | "History"
  | "Evaluation"
  | "Settings";

const NAV_ITEMS: { label: NavSection; icon: typeof MessageSquare }[] = [
  { label: "Ask", icon: MessageSquare },
  { label: "Schema", icon: Database },
  { label: "Semantic Layer", icon: BookOpen },
  { label: "History", icon: History },
  { label: "Evaluation", icon: BarChart3 },
  { label: "Settings", icon: Settings },
];

interface LayoutProps {
  activeSection: NavSection;
  onSelectSection: (section: NavSection) => void;
  children: ReactNode;
}

export function Layout({
  activeSection,
  onSelectSection,
  children,
}: LayoutProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [dark, setDark] = useState(false);
  const health = useHealth();

  const toggleTheme = () => {
    const nextDark = !dark;
    setDark(nextDark);
    document.documentElement.classList.toggle("dark", nextDark);
  };

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      <aside
        className={cn(
          "flex flex-col border-r bg-card transition-all duration-200",
          collapsed ? "w-16" : "w-60"
        )}
      >
        <div className="flex h-14 items-center justify-between border-b px-3">
          {!collapsed && (
            <span className="text-base font-semibold tracking-tight">
              TrustSQL
            </span>
          )}
          <Button
            variant="ghost"
            size="icon"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setCollapsed((prev) => !prev)}
          >
            {collapsed ? (
              <PanelLeftOpen className="h-4 w-4" />
            ) : (
              <PanelLeftClose className="h-4 w-4" />
            )}
          </Button>
        </div>

        <nav className="flex-1 space-y-1 p-2" aria-label="Primary navigation">
          {NAV_ITEMS.map(({ label, icon: Icon }) => {
            const active = activeSection === label;
            return (
              <button
                key={label}
                type="button"
                onClick={() => onSelectSection(label)}
                className={cn(
                  "flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                  active
                    ? "bg-primary/10 text-primary"
                    : "text-muted-foreground hover:bg-secondary hover:text-foreground"
                )}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {!collapsed && <span>{label}</span>}
              </button>
            );
          })}
        </nav>

        <div className="border-t p-3 text-xs text-muted-foreground">
          {!collapsed ? (
            <div>
              <div className="font-medium text-foreground">Connection</div>
              <div className="mt-1 rounded border bg-background px-2 py-1">
                demo_shop (read-only)
              </div>
            </div>
          ) : (
            <Database className="mx-auto h-4 w-4" aria-label="demo_shop" />
          )}
        </div>
      </aside>

      <div className="flex flex-1 flex-col">
        <header className="flex h-14 items-center justify-between border-b bg-card px-6">
          <h1 className="text-lg font-semibold">{activeSection}</h1>

          <div className="flex items-center gap-3">
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium"
            >
              <Activity className="h-3.5 w-3.5" />
              {health.isLoading && <span>API: Checking...</span>}
              {health.isError && (
                <span className="text-red-600 dark:text-red-400">
                  API: Offline
                </span>
              )}
              {health.isSuccess && (
                <span className="text-emerald-600 dark:text-emerald-400">
                  API: {health.data.status}
                </span>
              )}
            </div>

            <Button
              variant="outline"
              size="icon"
              aria-label="Toggle color theme"
              onClick={toggleTheme}
            >
              {dark ? (
                <Sun className="h-4 w-4" />
              ) : (
                <Moon className="h-4 w-4" />
              )}
            </Button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1100px] flex-1 p-6">
          {children}
        </main>
      </div>
    </div>
  );
}
