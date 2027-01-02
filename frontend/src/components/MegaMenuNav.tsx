import { useEffect, useRef, useState } from "react";
import {
  BarChart3,
  BookOpen,
  ChevronDown,
  Database,
  History,
  LayoutDashboard,
  Lightbulb,
  Lock,
  MessageSquareText,
  PlugZap,
  Settings,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import { cn } from "@/lib/utils";

interface MegaMenuItem {
  label: string;
  description: string;
  path: string;
  icon: LucideIcon;
  adminOnly?: boolean;
}

interface MegaMenuSection {
  id: "platform" | "data" | "intelligence" | "trust";
  label: string;
  align?: "left" | "right";
  heading: string;
  items: MegaMenuItem[];
  calloutTitle: string;
  calloutBody: string;
  calloutBadge: string;
}

const MEGA_MENU_SECTIONS: MegaMenuSection[] = [
  {
    id: "platform",
    label: "Platform",
    align: "left",
    heading: "Core Workspace",
    items: [
      {
        label: "Overview",
        description: "Executive KPIs, workspace health, and recent questions.",
        path: "/",
        icon: LayoutDashboard,
      },
      {
        label: "Ask TrustSQL",
        description: "Plain-English questions turned into validated SQL & charts.",
        path: "/ask",
        icon: MessageSquareText,
      },
      {
        label: "Settings",
        description: "Appearance, execution guardrails, and daily usage limits.",
        path: "/settings",
        icon: Settings,
      },
    ],
    calloutTitle: "AI-Native Business Intelligence",
    calloutBody:
      "Every answer is computed from real read-only SQL execution—never fabricated numbers.",
    calloutBadge: "10s Timeout · 1,000 Row Cap",
  },
  {
    id: "data",
    label: "Data",
    align: "left",
    heading: "Connections & Semantics",
    items: [
      {
        label: "Data Sources",
        description: "Connect PostgreSQL or upload CSV, Excel, JSON, and ZIP bundles.",
        path: "/sources",
        icon: PlugZap,
      },
      {
        label: "Data Explorer",
        description: "Inspect tables, column types, primary/foreign keys, and samples.",
        path: "/explorer",
        icon: Database,
      },
      {
        label: "Business Definitions",
        description: "Manage versioned metrics, dimensions, joins, and glossary terms.",
        path: "/definitions",
        icon: BookOpen,
      },
    ],
    calloutTitle: "Schema & Semantic Grounding",
    calloutBody:
      "ChromaDB retrieval and NetworkX join paths keep SQL anchored to approved definitions.",
    calloutBadge: "Versioned Semantic Layer",
  },
  {
    id: "intelligence",
    label: "Intelligence",
    align: "left",
    heading: "Analytics & Audit Trail",
    items: [
      {
        label: "Insights",
        description: "Deterministic business findings backed by stored evidence SQL.",
        path: "/insights",
        icon: Lightbulb,
      },
      {
        label: "Query History",
        description: "Search past queries, inspect SQL, and review confidence scores.",
        path: "/history",
        icon: History,
      },
      {
        label: "Evaluation Lab",
        description: "Run offline ablation benchmarks and confidence calibration.",
        path: "/lab",
        icon: BarChart3,
        adminOnly: true,
      },
    ],
    calloutTitle: "Calibrated Confidence",
    calloutBody:
      "Confidence scores combine AST checks, candidate agreement, and semantic coverage.",
    calloutBadge: "Evidence-Backed Results",
  },
  {
    id: "trust",
    label: "Trust & Safety",
    align: "right",
    heading: "Security & Guardrails",
    items: [
      {
        label: "Trust Center",
        description: "Inspect 9-step SQLGlot AST validation, read-only roles, and privacy.",
        path: "/trust",
        icon: ShieldCheck,
      },
    ],
    calloutTitle: "Defense-in-Depth Execution",
    calloutBody:
      "Full-tree SQLGlot AST inspection blocks DDL/DML, writable CTEs, and system catalogs before execution.",
    calloutBadge: "Read-Only Role Enforced",
  },
];

interface MegaMenuNavProps {
  isAdmin: boolean;
}

export function MegaMenuNav({ isAdmin }: MegaMenuNavProps) {
  const { pathname } = useLocation();
  const [openId, setOpenId] = useState<MegaMenuSection["id"] | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const triggerRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const closeTimerRef = useRef<number | null>(null);

  const clearCloseTimer = () => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  };

  const scheduleClose = () => {
    clearCloseTimer();
    closeTimerRef.current = window.setTimeout(() => {
      setOpenId(null);
    }, 120);
  };

  useEffect(() => {
    setOpenId(null);
  }, [pathname]);

  useEffect(() => {
    const handlePointerDown = (event: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setOpenId(null);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpenId(null);
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      clearCloseTimer();
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, []);

  const isPathActive = (path: string) =>
    path === "/" ? pathname === "/" : pathname.startsWith(path);

  return (
    <nav
      ref={containerRef}
      aria-label="Primary mega menu"
      className="relative hidden items-center gap-1 lg:flex"
      onMouseLeave={scheduleClose}
    >
      {MEGA_MENU_SECTIONS.map((section, idx) => {
        const visibleItems = section.items.filter(
          (item) => !item.adminOnly || isAdmin
        );
        const isOpen = openId === section.id;
        const hasActiveChild = visibleItems.some((item) =>
          isPathActive(item.path)
        );

        return (
          <div
            key={section.id}
            className="relative"
            onMouseEnter={() => {
              clearCloseTimer();
              setOpenId(section.id);
            }}
          >
            <button
              ref={(el) => {
                triggerRefs.current[idx] = el;
              }}
              type="button"
              aria-expanded={isOpen}
              aria-haspopup="menu"
              onClick={() => setOpenId(isOpen ? null : section.id)}
              onKeyDown={(e) => {
                if (e.key === "ArrowRight") {
                  e.preventDefault();
                  const next = (idx + 1) % MEGA_MENU_SECTIONS.length;
                  triggerRefs.current[next]?.focus();
                  if (openId) setOpenId(MEGA_MENU_SECTIONS[next].id);
                } else if (e.key === "ArrowLeft") {
                  e.preventDefault();
                  const prev =
                    (idx - 1 + MEGA_MENU_SECTIONS.length) %
                    MEGA_MENU_SECTIONS.length;
                  triggerRefs.current[prev]?.focus();
                  if (openId) setOpenId(MEGA_MENU_SECTIONS[prev].id);
                }
              }}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-small font-medium transition-colors duration-fast",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                isOpen || hasActiveChild
                  ? "bg-primary-soft/75 text-primary"
                  : "text-text-muted hover:bg-surface-2 hover:text-text"
              )}
            >
              <span>{section.label}</span>
              <ChevronDown
                className={cn(
                  "h-3.5 w-3.5 transition-transform duration-fast",
                  isOpen && "rotate-180"
                )}
                strokeWidth={1.75}
                aria-hidden="true"
              />
            </button>

            {isOpen ? (
              <div
                role="menu"
                aria-label={`${section.label} menu`}
                className={cn(
                  "absolute top-full z-40 mt-2 w-[540px] max-w-[calc(100vw-2rem)] rounded-xl border border-border bg-surface p-4 shadow-drawer",
                  "transition-all duration-fast ease-out",
                  section.align === "right" ? "right-0" : "left-0"
                )}
              >
                <div className="grid gap-4 sm:grid-cols-[1.35fr_1fr]">
                  <div>
                    <div className="mb-2 px-2 text-[11px] font-semibold uppercase tracking-wider text-text-muted">
                      {section.heading}
                    </div>
                    <div className="space-y-1">
                      {visibleItems.map((item) => {
                        const Icon = item.icon;
                        const active = isPathActive(item.path);
                        return (
                          <Link
                            key={item.path}
                            to={item.path}
                            role="menuitem"
                            onClick={() => setOpenId(null)}
                            className={cn(
                              "flex items-start gap-3 rounded-lg p-2.5 transition-colors duration-fast",
                              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                              active
                                ? "bg-primary-soft/70 text-text ring-1 ring-primary/25"
                                : "hover:bg-surface-2"
                            )}
                          >
                            <div
                              className={cn(
                                "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border",
                                active
                                  ? "border-primary/30 bg-primary-soft text-primary"
                                  : "border-border bg-surface-2 text-text-muted"
                              )}
                            >
                              <Icon
                                className="h-4 w-4"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                            </div>
                            <div className="min-w-0">
                              <div className="flex items-center gap-2 text-small font-medium text-text">
                                <span>{item.label}</span>
                                {active ? (
                                  <span className="h-1.5 w-1.5 rounded-full bg-primary" />
                                ) : null}
                              </div>
                              <p className="mt-0.5 text-caption leading-snug text-text-muted">
                                {item.description}
                              </p>
                            </div>
                          </Link>
                        );
                      })}
                    </div>
                  </div>

                  <div className="flex flex-col justify-between rounded-lg border border-border/80 bg-surface-2/60 p-3.5">
                    <div>
                      <div className="inline-flex items-center gap-1.5 rounded-full border border-primary/25 bg-primary-soft px-2 py-0.5 text-[11px] font-medium text-primary">
                        <Lock className="h-3 w-3" aria-hidden="true" />
                        <span>{section.calloutBadge}</span>
                      </div>
                      <h3 className="mt-2.5 text-small font-semibold text-text">
                        {section.calloutTitle}
                      </h3>
                      <p className="mt-1 text-caption leading-relaxed text-text-muted">
                        {section.calloutBody}
                      </p>
                    </div>
                  </div>
                </div>
              </div>
            ) : null}
          </div>
        );
      })}
    </nav>
  );
}
