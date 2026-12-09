import { useState } from "react";
import {
  LayoutDashboard,
  Lightbulb,
  Menu,
  MessageSquareText,
} from "lucide-react";
import { NavLink, useNavigate } from "react-router-dom";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { APP_ROUTES } from "@/lib/routes";
import { cn } from "@/lib/utils";

interface MobileTabBarProps {
  isAdmin: boolean;
}

const PRIMARY_TABS = [
  { label: "Overview", path: "/", icon: LayoutDashboard },
  { label: "Ask", path: "/ask", icon: MessageSquareText },
  { label: "Insights", path: "/insights", icon: Lightbulb },
];

export function MobileTabBar({ isAdmin }: MobileTabBarProps) {
  const [moreOpen, setMoreOpen] = useState(false);
  const navigate = useNavigate();

  const extraRoutes = APP_ROUTES.filter(
    (r) =>
      r.path !== "/" &&
      r.path !== "/ask" &&
      r.path !== "/insights" &&
      (!r.adminOnly || isAdmin)
  );

  return (
    <>
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-30 flex h-14 items-center justify-around border-t border-border bg-surface px-2 sm:hidden"
      >
        {PRIMARY_TABS.map(({ label, path, icon: Icon }) => (
          <NavLink
            key={path}
            to={path}
            end={path === "/"}
            className={({ isActive }) =>
              cn(
                "flex flex-1 flex-col items-center justify-center gap-0.5 rounded-md py-1 text-caption font-medium transition-colors duration-fast",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                isActive ? "text-primary" : "text-text-muted"
              )
            }
          >
            <Icon className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
            <span>{label}</span>
          </NavLink>
        ))}

        <button
          type="button"
          onClick={() => setMoreOpen(true)}
          aria-label="More navigation"
          className="flex flex-1 flex-col items-center justify-center gap-0.5 rounded-md py-1 text-caption font-medium text-text-muted transition-colors duration-fast hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Menu className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
          <span>More</span>
        </button>
      </nav>

      <Sheet open={moreOpen} onOpenChange={setMoreOpen}>
        <SheetContent side="bottom" className="p-0 sm:hidden">
          <SheetHeader>
            <SheetTitle>All Views</SheetTitle>
            <SheetDescription>Navigate to any TrustSQL screen</SheetDescription>
          </SheetHeader>
          <div className="grid grid-cols-2 gap-2 p-4">
            {extraRoutes.map((route) => {
              const Icon = route.icon;
              return (
                <button
                  key={route.id}
                  type="button"
                  onClick={() => {
                    setMoreOpen(false);
                    navigate(route.path);
                  }}
                  className="flex items-center gap-2.5 rounded-md border border-border bg-surface-2/50 px-3 py-2.5 text-left text-small font-medium text-text hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <Icon
                    className="h-4 w-4 shrink-0 text-primary"
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <span className="truncate">{route.label}</span>
                </button>
              );
            })}
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
