import type { ReactNode } from 'react';
import { NavLink } from 'react-router-dom';
import {
  BarChart3,
  Bug,
  CheckSquare,
  FolderKanban,
  Globe,
  LayoutDashboard,
  ListChecks,
  Play,
  Server,
  Settings,
  ShieldCheck,
  X,
} from 'lucide-react';

export interface NavItem {
  label: string;
  to: string;
  icon: ReactNode;
}

export const SIDEBAR_NAV_ITEMS: NavItem[] = [
  { label: 'Dashboard', to: '/', icon: <LayoutDashboard className="h-4 w-4" /> },
  { label: 'Projects', to: '/projects', icon: <FolderKanban className="h-4 w-4" /> },
  { label: 'Frontend Testing', to: '/frontend-testing', icon: <Globe className="h-4 w-4" /> },
  { label: 'Backend Testing', to: '/backend-testing', icon: <Server className="h-4 w-4" /> },
  { label: 'Test Cases', to: '/test-cases', icon: <ListChecks className="h-4 w-4" /> },
  { label: 'Approvals', to: '/approvals', icon: <CheckSquare className="h-4 w-4" /> },
  { label: 'Executions', to: '/executions', icon: <Play className="h-4 w-4" /> },
  { label: 'Execution Reports', to: '/execution-reports', icon: <BarChart3 className="h-4 w-4" /> },
  { label: 'Bug Reports', to: '/reports', icon: <Bug className="h-4 w-4" /> },
  { label: 'Settings', to: '/settings', icon: <Settings className="h-4 w-4" /> },
];

export interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

export function Sidebar({ mobileOpen, onCloseMobile }: SidebarProps) {
  const navContent = (
    <div className="flex h-full flex-col bg-white border-r border-slate-200">
      <div className="flex h-16 items-center justify-between border-b border-slate-200 px-5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-600 text-white shadow-xs">
            <ShieldCheck className="h-4 w-4" />
          </div>
          <div>
            <span className="block text-sm font-semibold text-slate-900 leading-tight">
              WebTester AI
            </span>
            <span className="block text-[11px] text-slate-500 leading-tight">
              QA Automation
            </span>
          </div>
        </div>
        <button
          type="button"
          onClick={onCloseMobile}
          aria-label="Close navigation"
          className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 lg:hidden"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <nav aria-label="Sidebar Navigation" className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        {SIDEBAR_NAV_ITEMS.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.to === '/'}
            onClick={onCloseMobile}
            className={({ isActive }) =>
              `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                isActive
                  ? 'bg-blue-50 text-blue-700'
                  : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
              }`
            }
          >
            {item.icon}
            <span>{item.label}</span>
          </NavLink>
        ))}
      </nav>

      <div className="border-t border-slate-200 p-4">
        <div className="rounded-lg bg-slate-50 px-3 py-2.5 text-xs text-slate-600 border border-slate-200/70">
          <p className="font-medium text-slate-800">Safe Execution Mode</p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            Approval required before Playwright runs
          </p>
        </div>
      </div>
    </div>
  );

  return (
    <>
      {/* Desktop fixed sidebar */}
      <aside className="hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:block lg:w-64">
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
