import { useState, type ReactNode } from "react";
import { AppHeader } from "@/components/AppHeader";
import { AppSidebar } from "@/components/AppSidebar";
import { CommandPalette } from "@/components/CommandPalette";
import { DetailsDrawerProvider } from "@/components/DetailsDrawer";
import { MobileTabBar } from "@/components/MobileTabBar";

interface LayoutProps {
  dark: boolean;
  onToggleTheme: () => void;
  isAdmin: boolean;
  onToggleAdmin: () => void;
  children: ReactNode;
}

export function Layout({
  dark,
  onToggleTheme,
  isAdmin,
  onToggleAdmin,
  children,
}: LayoutProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [activeSource, setActiveSource] = useState("demo_shop");

  return (
    <DetailsDrawerProvider>
      <div className="flex min-h-screen bg-bg text-text">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-small focus:font-medium focus:text-on-primary focus:outline-none focus:ring-2 focus:ring-ring"
        >
          Skip to main content
        </a>

        <AppSidebar
          collapsed={collapsed}
          onToggleCollapse={() => setCollapsed((prev) => !prev)}
          isAdmin={isAdmin}
        />

        <div className="flex min-w-0 flex-1 flex-col pb-16 sm:pb-0">
          <AppHeader
            dark={dark}
            onToggleTheme={onToggleTheme}
            onOpenCommandPalette={() => setPaletteOpen(true)}
            activeSource={activeSource}
            onSelectSource={setActiveSource}
            isAdmin={isAdmin}
            onToggleAdmin={onToggleAdmin}
          />

          <main id="main-content" tabIndex={-1} className="flex-1 overflow-x-clip focus:outline-none">
            {children}
          </main>
        </div>

        <MobileTabBar isAdmin={isAdmin} />

        <CommandPalette
          open={paletteOpen}
          onOpenChange={setPaletteOpen}
          isAdmin={isAdmin}
        />
      </div>
    </DetailsDrawerProvider>
  );
}
