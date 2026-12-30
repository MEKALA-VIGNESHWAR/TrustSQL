import {
  BarChart3,
  BookOpen,
  CalendarClock,
  Database,
  History,
  LayoutDashboard,
  LayoutGrid,
  Lightbulb,
  MessageSquareText,
  PlugZap,
  Settings,
  ShieldCheck,
  Users,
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
    id: "dashboards",
    label: "Dashboards",
    path: "/dashboards",
    group: "Analyze",
    icon: LayoutGrid,
    subtitle: "Live charts, KPIs & analytics canvases",
    prefetch: () => import("@/pages/DashboardsPage"),
  },
  {
    id: "reports",
    label: "Scheduled Reports",
    path: "/reports",
    group: "Analyze",
    icon: CalendarClock,
    subtitle: "Automated deliveries & metric alerts",
    prefetch: () => import("@/pages/ScheduledReportsPage"),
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
    id: "members",
    label: "Members",
    path: "/members",
    group: "Trust",
    icon: Users,
    subtitle: "Workspace RBAC & security audit trail",
    prefetch: () => import("@/pages/WorkspaceMembersPage"),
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
  if (pathname.startsWith("/dashboards")) {
    return APP_ROUTES.find((r) => r.id === "dashboards") ?? APP_ROUTES[0];
  }
  return (
    APP_ROUTES.find((r) => r.path === pathname) ??
    APP_ROUTES.find((r) => r.id === "ask") ??
    APP_ROUTES[0]
  );
}
