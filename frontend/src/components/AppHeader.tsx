import {
  ChevronDown,
  Database,
  Moon,
  Search,
  Shield,
  Sun,
  User,
} from "lucide-react";
import { useLocation, useNavigate } from "react-router-dom";
import { ConnectionStatus } from "@/components/ConnectionStatus";
import { MegaMenuNav } from "@/components/MegaMenuNav";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { getRouteForPath } from "@/lib/routes";

interface AppHeaderProps {
  dark: boolean;
  onToggleTheme: () => void;
  onOpenCommandPalette: () => void;
  activeSource: string;
  onSelectSource: (source: string) => void;
  isAdmin: boolean;
  onToggleAdmin: () => void;
}

export function AppHeader({
  dark,
  onToggleTheme,
  onOpenCommandPalette,
  activeSource,
  onSelectSource,
  isAdmin,
  onToggleAdmin,
}: AppHeaderProps) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const currentRoute = getRouteForPath(pathname);

  return (
    <header className="sticky top-0 z-20 flex h-[56px] items-center justify-between gap-3 border-b border-border bg-[var(--bg-sidebar,var(--surface))] px-4 sm:px-6">
      {/* Left: page title + Lightdash-style mega menu + source switcher */}
      <div className="flex min-w-0 items-center gap-3">
        <span className="truncate text-lead font-semibold text-text lg:hidden">
          {currentRoute.label}
        </span>

        <MegaMenuNav isAdmin={isAdmin} />

        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="outline"
              size="sm"
              aria-label="Switch data source"
              className="hidden gap-1.5 sm:inline-flex"
            >
              <Database
                className="h-4 w-4 text-primary"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <span className="font-mono text-caption">{activeSource}</span>
              <ChevronDown
                className="h-3.5 w-3.5 text-text-muted"
                strokeWidth={1.75}
                aria-hidden="true"
              />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            <DropdownMenuLabel>Workspace Data Sources</DropdownMenuLabel>
            <DropdownMenuItem onSelect={() => onSelectSource("demo_shop")}>
              <span>demo_shop (read-only)</span>
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => navigate("/sources")}>
              <span>Manage Data Sources…</span>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      {/* Right: Search/Ctrl+K, connection status, theme toggle, user menu */}
      <div className="flex items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={onOpenCommandPalette}
          aria-label="Open command palette"
          className="hidden gap-2 text-text-muted md:inline-flex"
        >
          <Search className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
          <span className="text-caption">Search</span>
          <kbd className="rounded border border-border bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-text-muted">
            Ctrl+K
          </kbd>
        </Button>

        <Button
          variant="ghost"
          size="icon"
          onClick={onOpenCommandPalette}
          aria-label="Open search"
          className="h-9 w-9 md:hidden"
        >
          <Search className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
        </Button>

        <ConnectionStatus />

        <Button
          variant="ghost"
          size="icon"
          aria-label="Toggle color theme"
          onClick={onToggleTheme}
          className="h-9 w-9"
        >
          {dark ? (
            <Sun className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
          ) : (
            <Moon className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
          )}
        </Button>

        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="outline"
              size="icon"
              aria-label="User menu"
              className="h-9 w-9 rounded-full"
            >
              <User className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuLabel>
              {isAdmin ? "Workspace Admin" : "Business Owner"}
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={onToggleAdmin}>
              <Shield className="h-4 w-4 text-primary" strokeWidth={1.75} aria-hidden="true" />
              <span>{isAdmin ? "Switch to Owner view" : "Enable Admin (Lab)"}</span>
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => navigate("/settings")}>
              <span>Settings</span>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </header>
  );
}
