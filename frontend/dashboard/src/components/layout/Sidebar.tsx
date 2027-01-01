import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import {
  BookOpen,
  Bug,
  CalendarClock,
  ChartLine,
  ChartNoAxesColumn,
  ChevronLeft,
  ChevronRight,
  ChevronsUpDown,
  History,
  Home,
  Layers,
  Loader2,
  LogOut,
  Palette,
  PanelLeft,
  Plus,
  Settings,
  ShieldCheck,
  SquareMenu,
  UserPlus,
  Wrench,
  X,
} from 'lucide-react';
import { listSessions, onSessionsChanged, type ChatSessionSummary } from '../../api/chatApi';
import type { ProjectOverview } from '../../api/projectHomeApi';
import { listProjects, type Project } from '../../api/projects';
import { useAuth } from '../../auth/AuthContext';
import { THEMES, useTheme, type ThemeName } from '../../theme';
import { lockedTab, SETTINGS, TOOLS, type DetailsTab } from '../chat/DetailsPanel';
import { placeAddress } from '../chat/places';
import { useProjectOverview } from '../chat/useProjectOverview';
import { timeAgo } from '../dateTime';
import { initialsOf } from '../initials';
import { OnboardingChecklist } from './OnboardingChecklist';
import { ShareDialog } from './ShareDialog';

const SELECTED_PROJECT_KEY = 'wt_selected_project'; // shared with useSelectedProject
const SETTINGS_PAGES = /^\/(schedules|settings)/;
const icon = 'h-4 w-4 shrink-0';

interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
  /** On a wide screen only a strip of icons shows. */
  folded: boolean;
  onFold: (folded: boolean) => void;
  apiHealthy?: boolean | null;
}

/** Only the icons show; each says its name when pointed at. */
const IconsOnly = createContext(false);

function numberAfter(pathname: string, start: string): number | null {
  if (!pathname.startsWith(start)) return null;
  return Number(pathname.slice(start.length).split('/')[0]) || null;
}

/** The project the open page belongs to; null on pages for all projects. */
function useOpenProject(projects: Project[], sessions: ChatSessionSummary[]): Project | null {
  const { pathname, search } = useLocation();
  const byId = (id: number | null | undefined) => projects.find((p) => p.id === id) ?? null;
  const fromAddress = Number(new URLSearchParams(search).get('project')) || null;
  // These also exist for all projects together.
  if (pathname === '/' || pathname === '/settings' || pathname === '/schedules') return byId(fromAddress);
  const sessionId = numberAfter(pathname, '/chat/');
  if (sessionId) return byId(sessions.find((s) => s.id === sessionId)?.project_id);
  if (pathname !== '/activity') return null;
  // The same choice as useSelectedProject makes there.
  return byId(fromAddress ?? Number(window.sessionStorage.getItem(SELECTED_PROJECT_KEY))) ?? projects[0] ?? null;
}

function Item({
  to,
  icon: picture,
  children,
  active,
  end = false,
  badge,
  onClick,
}: {
  to: string;
  icon: ReactNode;
  children: ReactNode;
  /** Needed where the address holds more than the path. */
  active?: boolean;
  end?: boolean;
  /** A count. */
  badge?: string;
  onClick: () => void;
}) {
  const iconsOnly = useContext(IconsOnly);
  return (
    <NavLink
      to={to}
      end={end}
      title={iconsOnly && typeof children === 'string' ? children : undefined}
      onClick={onClick}
      aria-current={active === undefined ? undefined : active ? 'page' : false}
      className={({ isActive }) =>
        `wt-nav-link flex items-center rounded-lg py-2 text-sm font-medium transition-colors gap-3 px-3 ${
          (active ?? isActive)
            ? 'wt-nav-active bg-blue-600 text-white shadow-sm'
            : 'text-slate-300 hover:bg-white/10 hover:text-white'
        }`
      }
    >
      {picture}
      <span className={iconsOnly ? 'sr-only' : 'min-w-0 flex-1 truncate'}>{children}</span>
      {badge && !iconsOnly && (
        // Said by the page itself, so a link is found by its name.
        <span aria-hidden="true" className="shrink-0 text-xs tabular-nums text-slate-400">
          {badge}
        </span>
      )}
    </NavLink>
  );
}

function GroupTitle({ children }: { children: string }) {
  if (useContext(IconsOnly)) return <Divider />;
  return <p className="wt-nav-group px-3 pb-1 pt-4 text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-400">{children}</p>;
}

function SessionLink({ session, active, onClick }: { session: ChatSessionSummary; active: boolean; onClick: () => void }) {
  const state = session.status === 'working' ? (session.activity ?? 'Working') : session.status === 'waiting' ? (session.activity ?? 'Waiting for you') : timeAgo(session.updated_at);
  const dot = session.status === 'working' ? 'bg-emerald-400 animate-pulse' : session.status === 'waiting' ? 'bg-blue-400' : 'bg-slate-500';
  return (
    <NavLink
      to={`/chat/${session.id}`}
      onClick={onClick}
      className={`wt-nav-link flex items-start gap-3 rounded-lg px-3 py-2 text-sm transition-colors ${
        active ? 'wt-nav-active bg-blue-600 text-white' : 'text-slate-300 hover:bg-white/10 hover:text-white'
      }`}
    >
      <span className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} aria-hidden="true" />
      <span className="min-w-0 flex-1">
        <span className="block truncate">{session.title}</span>
        <span className={`block text-xs ${session.status === 'waiting' ? 'text-blue-400' : 'text-slate-400'}`}>{state}</span>
      </span>
    </NavLink>
  );
}

/** There is nothing to see there yet. */
function LockedItem({ icon: picture, why, children }: { icon: ReactNode; why: string; children: string }) {
  const iconsOnly = useContext(IconsOnly);
  return (
    <button
      type="button"
      disabled
      title={iconsOnly ? `${children}: ${why}` : why}
      aria-label={`${children}, not started. ${why}`}
      className="flex w-full cursor-not-allowed items-center rounded-lg py-2 text-left text-sm font-medium text-slate-300 gap-3 px-3"
    >
      <span className="opacity-50">{picture}</span>
      {!iconsOnly && (
        <>
          <span className="min-w-0 flex-1 truncate opacity-50">{children}</span>
          <span className="shrink-0 rounded-md border border-white/15 px-1.5 py-0.5 text-[11px] text-slate-400">Not Started</span>
        </>
      )}
    </button>
  );
}

const Divider = () => <hr className="-mx-3 !my-2 border-white/10" />;

/** A row that does something in the sidebar itself instead of opening a page. */
function RowButton({ icon: picture, label, more = false, onClick, children }: { icon: ReactNode; label?: string; more?: boolean; onClick: () => void; children: string }) {
  const iconsOnly = useContext(IconsOnly);
  return (
    <button
      type="button"
      aria-label={label}
      title={iconsOnly ? (label ?? children) : undefined}
      onClick={onClick}
      className="wt-nav-link flex w-full items-center rounded-lg py-2 text-left text-sm font-medium text-slate-300 hover:bg-white/10 hover:text-white gap-3 px-3"
    >
      {picture}
      <span className={iconsOnly ? 'sr-only' : 'min-w-0 flex-1 truncate'}>{children}</span>
      {more && !iconsOnly && <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />}
    </button>
  );
}

function ProjectMenu({
  project,
  overview,
  running,
  onMenu,
  onShare,
  onClick,
}: {
  project: Project;
  overview: ProjectOverview | null;
  /** Tests run right now. */
  running: boolean;
  onMenu: (menu: Submenu) => void;
  onShare: () => void;
  onClick: () => void;
}) {
  const { pathname } = useLocation();
  const open = useOpenTab();
  const item = (tab: DetailsTab, picture: ReactNode, name: string, badge?: number) => {
    const locked = lockedTab(tab, overview);
    return locked ? (
      <LockedItem icon={picture} why={locked}>
        {name}
      </LockedItem>
    ) : (
      <Item to={placeAddress(project.id, tab, {}, pathname)} active={open === tab} icon={picture} badge={badge ? String(badge) : undefined} onClick={onClick}>
        {name}
      </Item>
    );
  };

  return (
    <>
      {item('sources', <BookOpen className={icon} />, 'Sources')}
      {item('tests', <SquareMenu className={icon} />, 'Test Cases', overview?.tests)}
      {item('runs', running ? <Loader2 className={`${icon} animate-spin`} aria-label="Running" /> : <ChartNoAxesColumn className={icon} />, 'Test Runs', overview?.runs)}
      {item('bugs', <Bug className={icon} />, 'Bugs')}
      {item('insights', <ChartLine className={icon} />, 'Insights')}
      {(
        [
          ['tools', 'Testing Tools', Wrench],
          ['settings', 'Settings', Settings],
        ] as const
      ).map(([menu, name, Icon]) => (
        <RowButton key={menu} icon={<Icon className={icon} />} more onClick={() => onMenu(menu)}>
          {name}
        </RowButton>
      ))}
      <RowButton icon={<UserPlus className={icon} />} onClick={onShare}>
        Share
      </RowButton>
    </>
  );
}

/** The menus that open in place of the project's own. */
type Submenu = 'tools' | 'settings';
const MENUS = { tools: { name: 'Testing Tools', tabs: TOOLS }, settings: { name: 'Settings', tabs: SETTINGS } };

/** The tab of the project that the address names. */
function useOpenTab(): string | null {
  const { pathname, search } = useLocation();
  return pathname === '/' || numberAfter(pathname, '/chat/') ? new URLSearchParams(search).get('tab') : null;
}

function TabMenu({ menu, projectId, onBack, onClick }: { menu: Submenu; projectId: number; onBack: () => void; onClick: () => void }) {
  const { pathname } = useLocation();
  const open = useOpenTab();
  const query = `?project=${projectId}`;
  return (
    <>
      <RowButton icon={<ChevronLeft className={icon} />} label="Back to the project" onClick={onBack}>
        {MENUS[menu].name}
      </RowButton>
      <Divider />
      {MENUS[menu].tabs.map((s) => (
        <Item key={s.tab} to={placeAddress(projectId, s.tab, {}, pathname)} active={open === s.tab} icon={s.icon} onClick={onClick}>
          {s.label}
        </Item>
      ))}
      {menu === 'settings' && (
        <>
          <GroupTitle>More</GroupTitle>
          <Item to={`/schedules${query}`} icon={<CalendarClock className={icon} />} onClick={onClick}>
            Test Schedules
          </Item>
          <Item to={`/settings${query}`} icon={<Settings className={icon} />} onClick={onClick}>
            App Settings
          </Item>
        </>
      )}
    </>
  );
}

function UserBox({ apiHealthy }: { apiHealthy?: boolean | null }) {
  const iconsOnly = useContext(IconsOnly);
  const { userEmail, fullName, logout } = useAuth();
  const navigate = useNavigate();
  const [theme, setTheme] = useTheme();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  const name = fullName ?? userEmail?.split('@')[0] ?? 'Guest';

  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [open]);

  return (
    <div ref={box} className="relative border-t border-white/10 px-3 py-2.5">
      {apiHealthy === false && (
        <p title="The server does not answer." className={`pb-2 font-medium text-red-400 ${iconsOnly ? 'text-center text-[10px]' : 'px-1 text-xs'}`}>
          {iconsOnly ? 'Offline' : 'The server does not answer.'}
        </p>
      )}
      {open && (
        <div className={`wt-popover absolute bottom-full z-20 mb-1 ${iconsOnly ? 'left-3 w-56' : 'inset-x-3'} rounded-xl border border-slate-200 bg-white p-1.5 text-sm text-slate-700 shadow-xl`}>
          <p className="truncate px-2.5 py-1.5 text-xs text-slate-500">{userEmail}</p>
          <label className="wt-look flex items-center gap-2.5 rounded-lg px-2.5 py-2 hover:bg-slate-100">
            <Palette className="h-4 w-4 shrink-0" aria-hidden />
            <select
              aria-label="Look"
              value={theme}
              onChange={(e) => setTheme(e.target.value as ThemeName)}
              // Not a form field to look at: the looks style those with a box.
              style={{ background: 'transparent', border: 0, boxShadow: 'none', padding: 0 }}
              className="w-full cursor-pointer bg-transparent focus:outline-none"
            >
              {THEMES.map((t) => (
                <option key={t.name} value={t.name}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            aria-label="Logout"
            onClick={() => {
              logout();
              navigate('/login', { replace: true });
            }}
            className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-slate-100"
          >
            <LogOut className="h-4 w-4 shrink-0" />
            Log out
          </button>
        </div>
      )}
      <button
        type="button"
        aria-label="Account menu"
        aria-expanded={open}
        title={iconsOnly ? name : undefined}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-2.5 rounded-lg py-1.5 text-left hover:bg-white/10 px-1"
      >
        <span aria-hidden="true" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-emerald-800 text-xs font-semibold text-emerald-50">
          {initialsOf(name)}
        </span>
        {!iconsOnly && (
          <>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-semibold text-white">{name}</span>
              <span className="block truncate text-xs text-slate-400">My workspace</span>
            </span>
            <ChevronsUpDown className="h-4 w-4 shrink-0 text-slate-400" />
          </>
        )}
      </button>
    </div>
  );
}

export function Sidebar({ mobileOpen, onCloseMobile, folded, onFold, apiHealthy }: SidebarProps) {
  const { pathname, search } = useLocation();
  const [projects, setProjects] = useState<Project[]>([]);
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [sessionsLoaded, setSessionsLoaded] = useState(false);
  const project = useOpenProject(projects, sessions);
  const sessionId = numberAfter(pathname, '/chat/');
  const isStart = pathname === '/';
  const { overview } = useProjectOverview(project?.id ?? null, pathname);
  const [sharing, setSharing] = useState(false);
  const openTab = useOpenTab();
  const fittingMenu: Submenu | null = SETTINGS_PAGES.test(pathname) || SETTINGS.some((s) => s.tab === openTab) ? 'settings' : TOOLS.some((t) => t.tab === openTab) ? 'tools' : null;
  const [menu, setMenu] = useState(fittingMenu);
  // The menu follows the page; going back in the menu does not leave the page.
  useEffect(() => setMenu(fittingMenu), [fittingMenu, pathname]);

  const load = useCallback(async () => {
    const [p, s] = await Promise.all([listProjects().catch(() => null), listSessions().catch(() => null)]);
    if (Array.isArray(p)) setProjects(p);
    if (Array.isArray(s)) {
      setSessions(s);
      setSessionsLoaded(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, pathname]);
  useEffect(() => onSessionsChanged(() => void load()), [load]);

  const recent = [...projects].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 8);
  const shownSessions = sessions.filter((s) => (project ? s.project_id === project.id : s.project_id === null)).slice(0, 12);
  const close = onCloseMobile;

  const sessionList = shownSessions.map((s) => (
    <SessionLink key={s.id} session={s} active={s.id === sessionId} onClick={close} />
  ));

  const navContent = (iconsOnly: boolean) => (
    <IconsOnly.Provider value={iconsOnly}>
      <div className="wt-sidebar flex h-full flex-col bg-slate-900">
        <div className={`wt-sidebar-head flex h-14 shrink-0 items-center overflow-hidden border-b border-white/10 ${iconsOnly ? 'justify-end px-[18px]' : 'justify-between px-4'}`}>
          {!iconsOnly && (
            <div className="flex items-center gap-2.5">
              <div className="wt-brand-mark flex h-7 w-7 items-center justify-center rounded-lg bg-blue-600 text-white shadow-xs">
                <ShieldCheck className="h-4 w-4" />
              </div>
              <span className="whitespace-nowrap text-base font-semibold text-white">WebTester AI</span>
            </div>
          )}
          <button
            type="button"
            onClick={() => onFold(!iconsOnly)}
            aria-label={iconsOnly ? 'Show navigation' : 'Hide navigation'}
            title={iconsOnly ? 'Show navigation' : 'Hide navigation'}
            className="hidden rounded-lg p-1.5 text-slate-400 hover:bg-white/10 lg:block"
          >
            <PanelLeft className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={close}
            aria-label="Close navigation"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-white/10 lg:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <nav aria-label="Sidebar Navigation" className="wt-sidebar-nav flex-1 space-y-0.5 overflow-y-auto overflow-x-hidden px-3 py-3">
          {project && menu ? (
            <TabMenu menu={menu} projectId={project.id} onBack={() => setMenu(null)} onClick={close} />
          ) : project ? (
            <>
              <NavLink
                to="/projects"
                onClick={close}
                aria-label="Back to all projects"
                title={iconsOnly ? `${project.name}: back to all projects` : undefined}
                className={`wt-nav-link flex items-center gap-2 rounded-lg py-1.5 text-sm text-white hover:bg-white/10 ${iconsOnly ? 'px-3' : 'px-2'}`}
              >
                <ChevronLeft className={icon} />
                {!iconsOnly && <span className="min-w-0 truncate font-semibold text-white">{project.name}</span>}
              </NavLink>
              <Divider />
              <ProjectMenu project={project} overview={overview} running={shownSessions.some((s) => s.activity?.startsWith('Running'))} onMenu={setMenu} onShare={() => setSharing(true)} onClick={close} />
              {iconsOnly ? <Divider /> : <p className="px-3 pb-1.5 pt-4 text-xs text-slate-400">Sessions</p>}
              <NavLink
                to={`/?project=${project.id}`}
                onClick={close}
                aria-current={isStart && search.includes('project=') ? 'page' : false}
                title={iconsOnly ? 'New Session' : undefined}
                className="wt-nav-link mb-1 flex items-center rounded-lg border border-white/15 bg-white/5 py-2 text-sm font-medium text-slate-300 hover:bg-white/10 hover:text-white gap-3 px-3"
              >
                <Plus className={icon} />
                <span className={iconsOnly ? 'sr-only' : 'truncate'}>New Session</span>
              </NavLink>
              {iconsOnly ? null : sessionsLoaded && shownSessions.length === 0 ? (
                <p className="px-3 pt-2 text-xs leading-relaxed text-slate-400">Ask the agent to test something, and the conversation shows here.</p>
              ) : (
                sessionList
              )}
            </>
          ) : (
            <>
              <Item to="/dashboard" icon={<Home className={icon} />} onClick={close}>
                Home
              </Item>
              <Item to="/projects" icon={<Layers className={icon} />} onClick={close}>
                All Projects
              </Item>
              <Item to="/schedules" icon={<CalendarClock className={icon} />} onClick={close}>
                Test Schedules
              </Item>
              <Item to="/settings" icon={<Settings className={icon} />} onClick={close}>
                Settings
              </Item>
              <GroupTitle>Recent Projects</GroupTitle>
              <Item to="/" end active={isStart} icon={<Plus className={icon} />} onClick={close}>
                New Project
              </Item>
              {recent.map((p) => (
                <Item key={p.id} to={`/?project=${p.id}`} active={false} icon={iconsOnly ? <span aria-hidden="true" className="flex w-4 shrink-0 justify-center text-xs font-semibold leading-4">{initialsOf(p.name)}</span> : <Layers className={icon} />} onClick={close}>
                  {p.name}
                </Item>
              ))}
              {!iconsOnly && shownSessions.length > 0 && <GroupTitle>Not a project yet</GroupTitle>}
              {!iconsOnly && sessionList}
            </>
          )}
        </nav>

        {project && (
          <div className="px-3 pb-2">
            {overview && !iconsOnly && <OnboardingChecklist key={project.id} overview={overview} onNavigate={close} />}
            <Divider />
            <Item to={`/activity?project=${project.id}`} icon={<History className={icon} />} onClick={close}>
              Activity Log
            </Item>
          </div>
        )}
        <UserBox apiHealthy={apiHealthy} />
      </div>
    </IconsOnly.Provider>
  );

  return (
    <>
      <aside className={`wt-sidebar-frame hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:block lg:transition-[width] lg:duration-300 lg:ease-in-out motion-reduce:transition-none ${folded ? 'wt-folded lg:w-16' : 'lg:w-64'}`}>{navContent(folded)}</aside>

      {/* Slides over the page on small screens. */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-[1px]" onClick={close} aria-hidden="true" />
          <aside className="wt-slide-in relative z-50 w-72 max-w-[85vw]">{navContent(false)}</aside>
        </div>
      )}
      {sharing && project && (
        <ShareDialog projectId={project.id} projectName={project.name} mayShare={overview?.may_share ?? false} onClose={() => setSharing(false)} />
      )}
    </>
  );
}
