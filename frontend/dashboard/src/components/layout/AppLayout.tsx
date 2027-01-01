import { useMemo, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { LayoutContext } from './layoutContext';
import { Sidebar } from './Sidebar';
import { TopBar } from './TopBar';

export interface AppLayoutProps {
  children: ReactNode;
  apiHealthy?: boolean | null;
}

const FOLDED_KEY = 'wt-sidebar-hidden';

function savedFolded(): boolean {
  try {
    return window.localStorage.getItem(FOLDED_KEY) === '1';
  } catch {
    return false;
  }
}

export function AppLayout({ children, apiHealthy }: AppLayoutProps) {
  const { pathname } = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [folded, setFolded] = useState(savedFolded);
  // The start page and the conversations use the whole height and have their own heading.
  const wholePage = pathname === '/' || pathname.startsWith('/chat/');

  const fold = (next: boolean) => {
    setFolded(next);
    try {
      window.localStorage.setItem(FOLDED_KEY, next ? '1' : '0');
    } catch {
      // Then the choice lasts until the page is reloaded.
    }
  };

  const layout = useMemo(() => ({ openMenu: () => setMobileOpen(true) }), []);

  return (
    <LayoutContext.Provider value={layout}>
      <div className="min-h-screen text-slate-900">
        <Sidebar
          mobileOpen={mobileOpen}
          onCloseMobile={() => setMobileOpen(false)}
          folded={folded}
          onFold={fold}
          apiHealthy={apiHealthy}
        />

        <div className={`flex min-h-screen flex-col wt-content lg:transition-[padding] lg:duration-300 lg:ease-in-out motion-reduce:transition-none ${folded ? 'wt-folded lg:pl-16' : 'lg:pl-64'}`}>
          {wholePage ? (
            children
          ) : (
            <>
              <TopBar apiHealthy={apiHealthy} />
              <main className="wt-main flex-1 px-4 py-5 sm:px-6 lg:px-8">
                <div className="mx-auto max-w-7xl">{children}</div>
              </main>
            </>
          )}
        </div>
      </div>
    </LayoutContext.Provider>
  );
}
