import { useMemo, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { LayoutContext } from './layoutContext';
import { Sidebar } from './Sidebar';
import { TopBar } from './TopBar';

export interface AppLayoutProps {
  children: ReactNode;
  apiHealthy?: boolean | null;
}

const HIDDEN_KEY = 'wt-sidebar-hidden';

function savedHidden(): boolean {
  try {
    return window.localStorage.getItem(HIDDEN_KEY) === '1';
  } catch {
    return false;
  }
}

export function AppLayout({ children, apiHealthy }: AppLayoutProps) {
  const { pathname } = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [sidebarHidden, setSidebarHidden] = useState(savedHidden);
  // The start page and the conversations use the whole height and have their own heading.
  const wholePage = pathname === '/' || pathname.startsWith('/chat/');

  const hideSidebar = (hidden: boolean) => {
    setSidebarHidden(hidden);
    try {
      window.localStorage.setItem(HIDDEN_KEY, hidden ? '1' : '0');
    } catch {
      // Then the choice lasts until the page is reloaded.
    }
  };

  const layout = useMemo(
    () => ({
      sidebarHidden,
      openMenu: () => {
        // On a wide screen the sidebar comes back; on a small one it slides over the page.
        if (window.matchMedia?.('(min-width: 1024px)').matches) hideSidebar(false);
        else setMobileOpen(true);
      },
    }),
    [sidebarHidden],
  );

  return (
    <LayoutContext.Provider value={layout}>
      <div className="min-h-screen text-slate-900">
        <Sidebar
          mobileOpen={mobileOpen}
          onCloseMobile={() => setMobileOpen(false)}
          hidden={sidebarHidden}
          onHide={() => hideSidebar(true)}
          apiHealthy={apiHealthy}
        />

        <div className={`flex min-h-screen flex-col ${sidebarHidden ? '' : 'wt-content lg:pl-64'}`}>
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
