import {
  BarChart3,
  BookOpen,
  Database,
  History,
  LayoutDashboard,
  Lightbulb,
  MessageSquareText,
  PlugZap,
  Settings,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";

export type NavGroupId = "Analyze" | "Data" | "Trust" | "System";

export interface AppRouteMeta {
  id: string;
  label: string;
  path: string;
  group: NavGroupId;
  icon: LucideIcon;
  adminOnly?: boolean;
  subtitle: string;
  prefetch?: () => Promise<unknown>;
}

export const APP_ROUTES: AppRouteMeta[] = [
  {
    id: "overview",
    label: "Overview",
    path: "/",
    group: "Analyze",
    icon: LayoutDashboard,
    subtitle: "Executive summary & pinned metrics",
    prefetch: () => import("@/pages/OverviewPage"),
  },
  {
    id: "ask",
    label: "Ask",
    path: "/ask",
    group: "Analyze",
    icon: MessageSquareText,
    subtitle: "Plain-English business intelligence",
  },
  {
    id: "insights",
    label: "Insights",
    path: "/insights",
    group: "Analyze",
    icon: Lightbulb,
    subtitle: "Verified findings & trends",
    prefetch: () => import("@/pages/InsightsPage"),
  },
  {
    id: "history",
    label: "History",
    path: "/history",
    group: "Analyze",
    icon: History,
    subtitle: "Past questions & audit trail",
    prefetch: () => import("@/pages/QueryHistoryPage"),
  },
  {
    id: "sources",
    label: "Data Sources",
    path: "/sources",
    group: "Data",
    icon: PlugZap,
    subtitle: "Connections & file uploads",
    prefetch: () => import("@/pages/DataSourcesPage"),
  },
  {
    id: "explorer",
    label: "Data Explorer",
    path: "/explorer",
    group: "Data",
    icon: Database,
    subtitle: "Tables, columns & relationships",
    prefetch: () => import("@/pages/DataExplorerPage"),
  },
  {
    id: "definitions",
    label: "Business Definitions",
    path: "/definitions",
    group: "Data",
    icon: BookOpen,
    subtitle: "Metrics, dimensions, joins & glossary",
    prefetch: () => import("@/pages/SemanticLayerPage"),
  },
  {
    id: "trust",
    label: "Trust Center",
    path: "/trust",
    group: "Trust",
    icon: ShieldCheck,
    subtitle: "Read-only isolation & SQL guardrails",
    prefetch: () => import("@/pages/TrustCenterPage"),
  },
  {
    id: "lab",
    label: "Lab",
    path: "/lab",
    group: "Trust",
    icon: BarChart3,
    adminOnly: true,
    subtitle: "Evaluation, calibration & ablations",
    prefetch: () => import("@/pages/EvaluationPage"),
  },
  {
    id: "settings",
    label: "Settings",
    path: "/settings",
    group: "System",
    icon: Settings,
    subtitle: "Workspace, locale & appearance",
    prefetch: () => import("@/pages/SettingsPage"),
  },
];

export const SIDEBAR_GROUP_ORDER: NavGroupId[] = ["Analyze", "Data", "Trust"];

export function getRouteForPath(pathname: string): AppRouteMeta {
  if (pathname.startsWith("/ask")) {
    return APP_ROUTES.find((r) => r.id === "ask") ?? APP_ROUTES[0];
  }
  return (
    APP_ROUTES.find((r) => r.path === pathname) ??
    APP_ROUTES.find((r) => r.id === "ask") ??
    APP_ROUTES[0]
  );
}
