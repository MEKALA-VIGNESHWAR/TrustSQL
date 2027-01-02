import { Suspense, lazy, useEffect, useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Navigate, Route, Routes } from "react-router-dom";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { Layout } from "@/components/Layout";
import { LoadingState } from "@/components/States";
import { ToastProvider } from "@/components/Toast";
import {
  applyThemeMode,
  getStoredThemeMode,
  resolveIsDark,
  type ThemeMode,
} from "@/lib/theme";
import { AskPage } from "@/pages/AskPage";

const OverviewPage = lazy(() =>
  import("@/pages/OverviewPage").then((m) => ({ default: m.OverviewPage }))
);
const DashboardsPage = lazy(() =>
  import("@/pages/DashboardsPage").then((m) => ({ default: m.DashboardsPage }))
);
const ScheduledReportsPage = lazy(() =>
  import("@/pages/ScheduledReportsPage").then((m) => ({
    default: m.ScheduledReportsPage,
  }))
);
const DataSourcesPage = lazy(() =>
  import("@/pages/DataSourcesPage").then((m) => ({ default: m.DataSourcesPage }))
);
const DatasetDetailsPage = lazy(() =>
  import("@/pages/DatasetDetailsPage").then((m) => ({ default: m.DatasetDetailsPage }))
);
const DataExplorerPage = lazy(() =>
  import("@/pages/DataExplorerPage").then((m) => ({
    default: m.DataExplorerPage,
  }))
);
const SemanticLayerPage = lazy(() =>
  import("@/pages/SemanticLayerPage").then((m) => ({
    default: m.SemanticLayerPage,
  }))
);
const InsightsPage = lazy(() =>
  import("@/pages/InsightsPage").then((m) => ({ default: m.InsightsPage }))
);
const QueryHistoryPage = lazy(() =>
  import("@/pages/QueryHistoryPage").then((m) => ({
    default: m.QueryHistoryPage,
  }))
);
const TrustCenterPage = lazy(() =>
  import("@/pages/TrustCenterPage").then((m) => ({ default: m.TrustCenterPage }))
);
const WorkspaceMembersPage = lazy(() =>
  import("@/pages/WorkspaceMembersPage").then((m) => ({
    default: m.WorkspaceMembersPage,
  }))
);
const EvaluationPage = lazy(() =>
  import("@/pages/EvaluationPage").then((m) => ({ default: m.EvaluationPage }))
);
const SettingsPage = lazy(() =>
  import("@/pages/SettingsPage").then((m) => ({ default: m.SettingsPage }))
);

export function TrustSqlShell() {
  const [themeMode, setThemeMode] = useState<ThemeMode>(() =>
    getStoredThemeMode()
  );
  const [dark, setDark] = useState<boolean>(() =>
    resolveIsDark(getStoredThemeMode())
  );
  const [isAdmin, setIsAdmin] = useState<boolean>(false);

  useEffect(() => {
    setDark(applyThemeMode(themeMode));

    if (
      themeMode !== "system" ||
      typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
    ) {
      return;
    }

    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const handleChange = () => {
      setDark(applyThemeMode("system"));
    };
    media.addEventListener("change", handleChange);
    return () => media.removeEventListener("change", handleChange);
  }, [themeMode]);

  const handleToggleTheme = () => {
    setThemeMode(dark ? "light" : "dark");
  };

  return (
    <Layout
      dark={dark}
      onToggleTheme={handleToggleTheme}
      isAdmin={isAdmin}
      onToggleAdmin={() => setIsAdmin((prev) => !prev)}
    >
      <ErrorBoundary>
        <Suspense
          fallback={
            <div className="p-6">
              <LoadingState label="Loading view..." />
            </div>
          }
        >
          <Routes>
            <Route path="/" element={<OverviewPage />} />
            <Route path="/ask" element={<AskPage />} />
            <Route path="/ask/:queryId" element={<AskPage />} />
            <Route path="/dashboards" element={<DashboardsPage />} />
            <Route path="/dashboards/:dashboardId" element={<DashboardsPage />} />
            <Route path="/reports" element={<ScheduledReportsPage />} />
            <Route path="/insights" element={<InsightsPage />} />
            <Route path="/history" element={<QueryHistoryPage mode="history" />} />
            <Route path="/sources" element={<DataSourcesPage />} />
            <Route path="/datasets/:datasetId" element={<DatasetDetailsPage />} />
            <Route path="/explorer" element={<DataExplorerPage />} />
            <Route path="/definitions" element={<SemanticLayerPage />} />
            <Route path="/trust" element={<TrustCenterPage />} />
            <Route path="/members" element={<WorkspaceMembersPage />} />
            <Route
              path="/lab"
              element={isAdmin ? <EvaluationPage /> : <Navigate to="/" replace />}
            />
            <Route
              path="/settings"
              element={
                <SettingsPage
                  dark={dark}
                  themeMode={themeMode}
                  onSelectThemeMode={setThemeMode}
                  onToggleTheme={handleToggleTheme}
                />
              }
            />
            <Route path="*" element={<Navigate to="/ask" replace />} />
          </Routes>
        </Suspense>
      </ErrorBoundary>
    </Layout>
  );
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
    },
  },
});

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <TrustSqlShell />
      </ToastProvider>
    </QueryClientProvider>
  );
}
