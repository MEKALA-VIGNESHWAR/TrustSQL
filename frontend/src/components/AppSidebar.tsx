import {
  Gauge,
  PanelLeftClose,
  PanelLeftOpen,
} from "lucide-react";
import { NavLink, useMatch } from "react-router-dom";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  APP_ROUTES,
  SIDEBAR_GROUP_ORDER,
  type AppRouteMeta,
} from "@/lib/routes";
import { cn } from "@/lib/utils";

interface AppSidebarProps {
  collapsed: boolean;
  onToggleCollapse: () => void;
  isAdmin: boolean;
}

function SidebarNavItem({
  route,
  railOnly,
}: {
  route: AppRouteMeta;
  railOnly: boolean;
}) {
  const Icon = route.icon;
  const isActive = Boolean(useMatch({ path: route.path, end: route.path === "/" }));
  const prefetch = () => {
    void route.prefetch?.();
  };

  const link = (
    <NavLink
      to={route.path}
      end={route.path === "/"}
      aria-label={route.label}
      onMouseEnter={prefetch}
      onFocus={prefetch}
      className={cn(
        "flex items-center rounded-md text-small font-medium transition-colors duration-fast ease-out",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-surface",
        railOnly ? "mx-auto h-10 w-10 justify-center" : "gap-2.5 px-2.5 py-2",
        isActive
          ? "border-l-2 border-accent bg-[var(--accent-crimson-soft,var(--primary-soft))] text-text"
          : "text-text-muted hover:bg-surface-2 hover:text-text"
      )}
    >
      <Icon className="h-5 w-5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
      {!railOnly ? <span className="truncate">{route.label}</span> : null}
    </NavLink>
  );

  if (!railOnly) {
    return link;
  }

  return (
    <Tooltip>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent side="right">{route.label}</TooltipContent>
    </Tooltip>
  );
}

export function AppSidebar({
  collapsed,
  onToggleCollapse,
  isAdmin,
}: AppSidebarProps) {
  const settingsRoute = APP_ROUTES.find((r) => r.id === "settings");

  return (
    <TooltipProvider delayDuration={150}>
      {/* Hidden below 640px; 64px rail at 640-1024px; 232px (or 64px collapsed) at >=1024px */}
      <aside
        aria-label="Primary sidebar"
        className={cn(
          "hidden shrink-0 border-r border-border bg-[var(--bg-sidebar,var(--surface))] sm:flex sm:flex-col",
          "w-[64px]",
          !collapsed && "lg:w-[232px]"
        )}
      >
        <div className="sticky top-0 flex h-screen flex-col">
          {/* Brand + collapse toggle */}
          <div
            className={cn(
              "flex h-[56px] shrink-0 items-center border-b border-border px-3",
              collapsed ? "justify-center" : "justify-center lg:justify-between"
            )}
          >
            <NavLink
              to="/"
              aria-label="TrustSQL home"
              className="flex items-center gap-2.5 rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-primary-soft text-primary">
                <Gauge className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
              </div>
              {!collapsed ? (
                <span className="hidden text-lead font-semibold tracking-tight text-text lg:inline">
                  TrustSQL
                </span>
              ) : null}
            </NavLink>

            <Button
              variant="ghost"
              size="icon"
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              onClick={onToggleCollapse}
              className={cn(
                "hidden h-8 w-8 lg:inline-flex",
                collapsed && "lg:hidden"
              )}
            >
              <PanelLeftClose
                className="h-4 w-4"
                strokeWidth={1.75}
                aria-hidden="true"
              />
            </Button>
          </div>

          {/* Nav groups */}
          <nav
            aria-label="Primary navigation"
            className="scrollbar-thin flex-1 space-y-5 overflow-y-auto px-2 py-4"
          >
            {SIDEBAR_GROUP_ORDER.map((group) => {
              const items = APP_ROUTES.filter(
                (r) => r.group === group && (!r.adminOnly || isAdmin)
              );
              if (items.length === 0) {
                return null;
              }
              return (
                <div key={group}>
                  {!collapsed ? (
                    <div className="mb-1.5 hidden px-2.5 text-caption font-semibold uppercase tracking-wider text-text-muted lg:block">
                      {group}
                    </div>
                  ) : null}
                  <div className="space-y-1">
                    {items.map((route) => (
                      <div key={route.id}>
                        {/* Tablet rail (sm..lg) or collapsed desktop */}
                        <div className={cn(collapsed ? "block" : "block lg:hidden")}>
                          <SidebarNavItem route={route} railOnly />
                        </div>
                        {/* Expanded desktop (>=lg) */}
                        {!collapsed ? (
                          <div className="hidden lg:block">
                            <SidebarNavItem route={route} railOnly={false} />
                          </div>
                        ) : null}
                      </div>
                    ))}
                  </div>
                </div>
              );
            })}
          </nav>

          {/* Bottom Settings + expand button when collapsed */}
          <div className="shrink-0 space-y-1 border-t border-border px-2 py-3">
            {collapsed ? (
              <div className="hidden justify-center pb-1 lg:flex">
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label="Expand sidebar"
                  onClick={onToggleCollapse}
                  className="h-8 w-8"
                >
                  <PanelLeftOpen
                    className="h-4 w-4"
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                </Button>
              </div>
            ) : null}
            {settingsRoute ? (
              <>
                <div className={cn(collapsed ? "block" : "block lg:hidden")}>
                  <SidebarNavItem route={settingsRoute} railOnly />
                </div>
                {!collapsed ? (
                  <div className="hidden lg:block">
                    <SidebarNavItem route={settingsRoute} railOnly={false} />
                  </div>
                ) : null}
              </>
            ) : null}
          </div>
        </div>
      </aside>
    </TooltipProvider>
  );
}
