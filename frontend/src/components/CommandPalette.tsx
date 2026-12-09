import { useEffect, useMemo, useState } from "react";
import { ArrowRight, Search } from "lucide-react";
import { useNavigate } from "react-router-dom";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { APP_ROUTES } from "@/lib/routes";

interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  isAdmin: boolean;
}

export function CommandPalette({
  open,
  onOpenChange,
  isAdmin,
}: CommandPaletteProps) {
  const navigate = useNavigate();
  const [query, setQuery] = useState("");

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        onOpenChange(!open);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onOpenChange]);

  useEffect(() => {
    if (!open) {
      setQuery("");
    }
  }, [open]);

  const filteredRoutes = useMemo(() => {
    const q = query.trim().toLowerCase();
    return APP_ROUTES.filter((route) => {
      if (route.adminOnly && !isAdmin) {
        return false;
      }
      if (!q) {
        return true;
      }
      return (
        route.label.toLowerCase().includes(q) ||
        route.subtitle.toLowerCase().includes(q) ||
        route.group.toLowerCase().includes(q)
      );
    });
  }, [query, isAdmin]);

  const handleSelect = (path: string) => {
    onOpenChange(false);
    navigate(path);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="gap-0 overflow-hidden p-0 sm:max-w-[520px]">
        <DialogHeader className="sr-only">
          <DialogTitle>Command palette</DialogTitle>
          <DialogDescription>
            Jump to any TrustSQL screen or action.
          </DialogDescription>
        </DialogHeader>

        <div className="flex items-center gap-2.5 border-b border-border px-4 py-3">
          <Search
            className="h-4 w-4 shrink-0 text-text-muted"
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <Input
            aria-label="Search screens and actions"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to a screen (Overview, Ask, Data Sources...)"
            autoFocus
            className="h-7 border-0 bg-transparent p-0 text-body focus-visible:ring-0 focus-visible:ring-offset-0"
          />
          <kbd className="rounded border border-border bg-surface-2 px-1.5 py-0.5 font-mono text-caption text-text-muted">
            Esc
          </kbd>
        </div>

        <div className="scrollbar-thin max-h-[320px] overflow-y-auto p-2">
          {filteredRoutes.length === 0 ? (
            <p className="px-3 py-6 text-center text-small text-text-muted">
              No matching screens found.
            </p>
          ) : (
            <ul role="listbox" aria-label="Navigation commands" className="space-y-0.5">
              {filteredRoutes.map((route) => {
                const Icon = route.icon;
                return (
                  <li key={route.id}>
                    <button
                      type="button"
                      onClick={() => handleSelect(route.path)}
                      className="flex w-full items-center justify-between rounded-md px-3 py-2 text-left transition-colors duration-fast hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      <span className="flex items-center gap-2.5">
                        <Icon
                          className="h-4 w-4 text-primary"
                          strokeWidth={1.75}
                          aria-hidden="true"
                        />
                        <span>
                          <span className="block text-small font-medium text-text">
                            {route.label}
                          </span>
                          <span className="block text-caption text-text-muted">
                            {route.subtitle}
                          </span>
                        </span>
                      </span>
                      <span className="flex items-center gap-1.5 text-caption text-text-muted">
                        <span>{route.group}</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
