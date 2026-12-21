import { Fragment, type ReactNode } from 'react';
import { NavLink } from 'react-router-dom';
import { FolderKanban, Globe, LayoutDashboard, Search, Server, ShieldCheck, X } from 'lucide-react';

export interface NavItem {
  label: string;
  to: string;
  icon: ReactNode;
  /** Heading shown above the first item of a group, in the looks that show headings. */
  group?: string;
}

export const SIDEBAR_NAV_ITEMS: NavItem[] = [
  { label: 'Dashboard', to: '/', group: 'Workspace', icon: <LayoutDashboard className="h-4 w-4" /> },
  { label: 'Projects', to: '/projects', icon: <FolderKanban className="h-4 w-4" /> },
  { label: 'Frontend Testing', to: '/frontend-testing', group: 'Testing', icon: <Globe className="h-4 w-4" /> },
  { label: 'Backend Testing', to: '/backend-testing', icon: <Server className="h-4 w-4" /> },
  { label: 'SEO Testing', to: '/seo-testing', icon: <Search className="h-4 w-4" /> },
];

export interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

export function Sidebar({ mobileOpen, onCloseMobile }: SidebarProps) {
  const navContent = (
    <div className="wt-sidebar flex h-full flex-col bg-slate-900">
      <div className="wt-sidebar-head flex h-14 items-center justify-between border-b border-white/10 px-4">
        <div className="flex items-center gap-2.5">
          <div className="wt-brand-mark flex h-8 w-8 items-center justify-center rounded-lg bg-blue-600 text-white shadow-xs">
            <ShieldCheck className="h-4 w-4" />
          </div>
          <div>
            <span className="block text-sm font-semibold text-white leading-tight">WebTester AI</span>
            <span className="block text-[11px] text-slate-400 leading-tight">QA Automation</span>
          </div>
        </div>
        <button
          type="button"
          onClick={onCloseMobile}
          aria-label="Close navigation"
          className="rounded-lg p-1.5 text-slate-400 hover:bg-white/10 lg:hidden"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <nav aria-label="Sidebar Navigation" className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        {SIDEBAR_NAV_ITEMS.map((item) => (
          <Fragment key={item.to}>
            {item.group && (
              <p className="wt-nav-group px-3 pb-1 pt-3 text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-400">
                {item.group}
              </p>
            )}
            <NavLink
              to={item.to}
              end={item.to === '/'}
              onClick={onCloseMobile}
              className={({ isActive }) =>
                `wt-nav-link flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                  isActive
                    ? 'wt-nav-active bg-blue-600 text-white shadow-sm'
                    : 'text-slate-300 hover:bg-white/10 hover:text-white'
                }`
              }
            >
              {item.icon}
              <span>{item.label}</span>
            </NavLink>
          </Fragment>
        ))}
      </nav>

      <p className="flex items-center gap-2 border-t border-white/10 px-5 py-4 text-xs text-slate-400">
        <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
        Tests run only when you click Execute
      </p>
    </div>
  );

  return (
    <>
      {/* Desktop fixed sidebar */}
      <aside className="wt-sidebar-frame hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:block lg:w-60">
        {navContent}
      </aside>

      {/* Mobile slide-over sidebar */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-900/40 backdrop-blur-[1px]"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside className="relative z-50 w-64 max-w-[80vw]">{navContent}</aside>
        </div>
      )}
    </>
  );
}
