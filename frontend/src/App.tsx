import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Layout, type NavSection } from "@/components/Layout";
import { HomePage } from "@/pages/HomePage";

export function TrustSqlShell() {
  const [activeSection, setActiveSection] = useState<NavSection>("Ask");

  return (
    <Layout activeSection={activeSection} onSelectSection={setActiveSection}>
      <HomePage section={activeSection} />
    </Layout>
  );
}

const queryClient = new QueryClient();

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <TrustSqlShell />
    </QueryClientProvider>
  );
}
