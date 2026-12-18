import { useState, type ReactNode } from 'react';
import { Sidebar } from './Sidebar';
import { TopBar } from './TopBar';

export interface AppLayoutProps {
  children: ReactNode;
  apiHealthy?: boolean | null;
}

export function AppLayout({ children, apiHealthy }: AppLayoutProps) {
  const [mobileOpen, setMobileOpen] = useState(false);

  return (
    <div className="min-h-screen text-slate-900">
      <Sidebar mobileOpen={mobileOpen} onCloseMobile={() => setMobileOpen(false)} />

      <div className="flex min-h-screen flex-col lg:pl-60">
        <TopBar
          onOpenMobileMenu={() => setMobileOpen(true)}
          apiHealthy={apiHealthy}
        />
        <main className="flex-1 px-4 py-5 sm:px-6 lg:px-8">
          <div className="mx-auto max-w-7xl">{children}</div>
        </main>
      </div>
    </div>
  );
}
