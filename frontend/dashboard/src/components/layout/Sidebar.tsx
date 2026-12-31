import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import {
  BookOpen,
  CalendarClock,
  ChartLine,
  ChartNoAxesColumn,
  ChevronLeft,
  ChevronRight,
  ChevronsUpDown,
  FileCode2,
  History,
  Home,
  Layers,
  Loader2,
  LogOut,
  Palette,
  PanelLeft,
  Plus,
  Search,
  Settings,
  ShieldCheck,
  SquareMenu,
  UserPlus,
  X,
} from 'lucide-react';
import { listSessions, onSessionsChanged, type ChatSessionSummary } from '../../api/chatApi';
import { apiRequest } from '../../api/client';
import type { ProjectOverview } from '../../api/projectHomeApi';
import { listProjects, type Project } from '../../api/projects';
import { useAuth } from '../../auth/AuthContext';
import { THEMES, useTheme, type ThemeName } from '../../theme';
import { lockedTab, SETTINGS, type DetailsTab } from '../chat/DetailsPanel';
import { useProjectOverview } from '../chat/useProjectOverview';
import { timeAgo } from '../dateTime';
import { OnboardingChecklist } from './OnboardingChecklist';
import { ShareDialog } from './ShareDialog';

const SELECTED_PROJECT_KEY = 'wt_selected_project'; // shared with useSelectedProject
const PROJECT_PAGES = ['/frontend-testing', '/backend-testing', '/code-analysis', '/seo-testing', '/insights', '/activity', '/sources'];
const SETTINGS_PAGES = /^\/(projects\/\d|schedules|settings|code-analysis|seo-testing)/;
const icon = 'h-4 w-4 shrink-0';

interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
  hidden: boolean;
  onHide: () => void;
  apiHealthy?: boolean | null;
}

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
  const projectId = numberAfter(pathname, '/projects/');
  if (projectId) return byId(projectId);
  if (!PROJECT_PAGES.some((page) => pathname.startsWith(page))) return null;
  // The same choice as useSelectedProject makes for these pages.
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
  return (
    <NavLink
      to={to}
      end={end}
      onClick={onClick}
      aria-current={active === undefined ? undefined : active ? 'page' : false}
      className={({ isActive }) =>
        `wt-nav-link flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
          (active ?? isActive)
            ? 'wt-nav-active bg-blue-600 text-white shadow-sm'
            : 'text-slate-300 hover:bg-white/10 hover:text-white'
        }`
      }
    >
      {picture}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {badge && (
        // Said by the page itself, so a link is found by its name.
        <span aria-hidden="true" className="shrink-0 text-xs tabular-nums text-slate-400">
          {badge}
        </span>
      )}
    </NavLink>
  );
}

function GroupTitle({ children }: { children: string }) {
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
  return (
    <button type="button" disabled title={why} aria-label={`${children}, not started. ${why}`} className="flex w-full cursor-not-allowed items-center gap-3 rounded-lg px-3 py-2 text-left text-sm font-medium text-slate-300">
      <span className="opacity-50">{picture}</span>
      <span className="min-w-0 flex-1 truncate opacity-50">{children}</span>
      <span className="shrink-0 rounded-md border border-white/15 px-1.5 py-0.5 text-[11px] text-slate-400">Not Started</span>
    </button>
  );
}

const Divider = () => <hr className="-mx-3 !my-2 border-white/10" />;
const rowClass = 'wt-nav-link flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm font-medium text-slate-300 hover:bg-white/10 hover:text-white';

function ProjectMenu({
  project,
  overview,
  running,
  onSettings,
  onShare,
  onClick,
}: {
  project: Project;
  overview: ProjectOverview | null;
  /** Tests run right now. */
  running: boolean;
  onSettings: () => void;
  onShare: () => void;
  onClick: () => void;
}) {
  const { pathname } = useLocation();
  const to = (tab: DetailsTab) => tabAddress(pathname, project.id, tab);
  const step = /^\/(frontend|backend)-testing/.test(pathname) ? pathname.split('/')[2] || 'setup' : null;
  const item = (tab: DetailsTab, picture: ReactNode, name: string, active: boolean, badge?: number) => {
    const locked = lockedTab(tab, overview);
    return locked ? (
      <LockedItem icon={picture} why={locked}>
        {name}
      </LockedItem>
    ) : (
      <Item to={to(tab)} active={active} icon={picture} badge={badge ? String(badge) : undefined} onClick={onClick}>
        {name}
      </Item>
    );
  };

  return (
    <>
      {item('sources', <BookOpen className={icon} />, 'Sources', pathname === '/sources')}
      {item('tests', <SquareMenu className={icon} />, 'Test Cases', step === 'test-cases', overview?.tests)}
      {item('runs', running ? <Loader2 className={`${icon} animate-spin`} aria-label="Running" /> : <ChartNoAxesColumn className={icon} />, 'Test Runs', step === 'execution' || step === 'reports' || step === 'bugs', overview?.runs)}
      {item('insights', <ChartLine className={icon} />, 'Insights', false)}
      <button type="button" onClick={onSettings} className={rowClass}>
        <Settings className={icon} />
        <span className="flex-1">Settings</span>
        <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
      </button>
      <button type="button" onClick={onShare} className={rowClass}>
        <UserPlus className={icon} />
        Share
      </button>
    </>
  );
}

/** In a conversation a tab opens next to it. */
const tabAddress = (pathname: string, projectId: number, tab: DetailsTab) => (numberAfter(pathname, '/chat/') ? `${pathname}?tab=${tab}` : `/?project=${projectId}&tab=${tab}`);

function SettingsMenu({ projectId, onBack, onClick }: { projectId: number; onBack: () => void; onClick: () => void }) {
  const { pathname, search } = useLocation();
  const open = pathname === '/' || numberAfter(pathname, '/chat/') ? new URLSearchParams(search).get('tab') : null;
  const query = `?project=${projectId}`;
  return (
    <>
      <button type="button" aria-label="Back to the project" onClick={onBack} className={rowClass}>
        <ChevronLeft className={icon} />
        Settings
      </button>
      <Divider />
      {SETTINGS.map((s) => (
        <Item key={s.tab} to={tabAddress(pathname, projectId, s.tab)} active={open === s.tab} icon={s.icon} onClick={onClick}>
          {s.label}
        </Item>
      ))}
      <GroupTitle>More</GroupTitle>
      <Item to={`/schedules${query}`} icon={<CalendarClock className={icon} />} onClick={onClick}>
        Test Schedules
      </Item>
      <Item to={`/code-analysis${query}`} icon={<FileCode2 className={icon} />} onClick={onClick}>
        Code Analysis
      </Item>
      <Item to={`/seo-testing${query}`} icon={<Search className={icon} />} onClick={onClick}>
        SEO Testing
      </Item>
      <Item to={`/settings${query}`} icon={<Settings className={icon} />} onClick={onClick}>
        App Settings
      </Item>
    </>
  );
}

function UserBox({ apiHealthy }: { apiHealthy?: boolean | null }) {
  const { userEmail, logout } = useAuth();
  const navigate = useNavigate();
  const [theme, setTheme] = useTheme();
  const [open, setOpen] = useState(false);
  const [fullName, setFullName] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let left = false;
    setFullName(null);
    if (!userEmail) return;
    apiRequest<{ full_name?: string | null }>('/api/v1/auth/me')
      .then((me) => !left && setFullName(me?.full_name?.trim() || null))
      .catch(() => undefined); // Then the first part of the email address stands there.
    return () => {
      left = true;
    };
  }, [userEmail]);
  const name = fullName ?? userEmail?.split('@')[0] ?? 'Guest';
  const words = name.split(/[\s._-]+/).filter(Boolean);
  const initials = (words.length > 1 ? words[0][0] + words[words.length - 1][0] : name.slice(0, 2)).toUpperCase();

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
      {apiHealthy === false && <p className="px-1 pb-2 text-xs font-medium text-red-400">The server does not answer.</p>}
      {open && (
        <div className="wt-popover absolute inset-x-3 bottom-full z-20 mb-1 rounded-xl border border-slate-200 bg-white p-1.5 text-sm text-slate-700 shadow-xl">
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
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-2.5 rounded-lg px-1 py-1.5 text-left hover:bg-white/10"
      >
        <span aria-hidden="true" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-emerald-800 text-xs font-semibold text-emerald-50">
          {initials}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold text-white">{name}</span>
          <span className="block truncate text-xs text-slate-400">My workspace</span>
        </span>
        <ChevronsUpDown className="h-4 w-4 shrink-0 text-slate-400" />
      </button>
    </div>
  );
}

export function Sidebar({ mobileOpen, onCloseMobile, hidden, onHide, apiHealthy }: SidebarProps) {
  const { pathname, search } = useLocation();
  const [projects, setProjects] = useState<Project[]>([]);
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [sessionsLoaded, setSessionsLoaded] = useState(false);
  const project = useOpenProject(projects, sessions);
  const sessionId = numberAfter(pathname, '/chat/');
  const isStart = pathname === '/';
  const { overview } = useProjectOverview(project?.id ?? null, pathname);
  const [sharing, setSharing] = useState(false);
  const onSettingsPage = SETTINGS_PAGES.test(pathname) || ((pathname === '/' || sessionId !== null) && SETTINGS.some((s) => s.tab === new URLSearchParams(search).get('tab')));
  const [inSettings, setInSettings] = useState(onSettingsPage);
  // The menu follows the page; going back in the menu does not leave the page.
  useEffect(() => setInSettings(onSettingsPage), [onSettingsPage, pathname]);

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

  const navContent = (
    <div className="wt-sidebar flex h-full flex-col bg-slate-900">
      <div className="wt-sidebar-head flex h-14 shrink-0 items-center justify-between border-b border-white/10 px-4">
        <div className="flex items-center gap-2.5">
          <div className="wt-brand-mark flex h-7 w-7 items-center justify-center rounded-lg bg-blue-600 text-white shadow-xs">
            <ShieldCheck className="h-4 w-4" />
          </div>
          <span className="text-base font-semibold text-white">WebTester AI</span>
        </div>
        <button
          type="button"
          onClick={onHide}
          aria-label="Hide navigation"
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

      <nav aria-label="Sidebar Navigation" className="flex-1 space-y-0.5 overflow-y-auto px-3 py-3">
        {project && inSettings ? (
          <SettingsMenu projectId={project.id} onBack={() => setInSettings(false)} onClick={close} />
        ) : project ? (
          <>
            <NavLink
              to="/projects"
              onClick={close}
              aria-label="Back to all projects"
              className="wt-nav-link flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-white hover:bg-white/10"
            >
              <ChevronLeft className={icon} />
              <span className="min-w-0 truncate font-semibold text-white">{project.name}</span>
            </NavLink>
            <Divider />
            <ProjectMenu project={project} overview={overview} running={shownSessions.some((s) => s.activity?.startsWith('Running'))} onSettings={() => setInSettings(true)} onShare={() => setSharing(true)} onClick={close} />
            <p className="px-3 pb-1.5 pt-4 text-xs text-slate-400">Sessions</p>
            <NavLink
              to={`/?project=${project.id}`}
              onClick={close}
              aria-current={isStart && search.includes('project=') ? 'page' : false}
              className="wt-nav-link mb-1 flex items-center gap-3 rounded-lg border border-white/15 bg-white/5 px-3 py-2 text-sm font-medium text-slate-300 hover:bg-white/10 hover:text-white"
            >
              <Plus className={icon} />
              New Session
            </NavLink>
            {sessionsLoaded && shownSessions.length === 0 ? (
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
              <Item key={p.id} to={`/?project=${p.id}`} active={false} icon={<Layers className={icon} />} onClick={close}>
                {p.name}
              </Item>
            ))}
            {shownSessions.length > 0 && <GroupTitle>Not a project yet</GroupTitle>}
            {sessionList}
          </>
        )}
      </nav>

      {project && (
        <div className="px-3 pb-2">
          {overview && <OnboardingChecklist key={project.id} overview={overview} onNavigate={close} />}
          <Divider />
          <Item to={`/activity?project=${project.id}`} icon={<History className={icon} />} onClick={close}>
            Activity Log
          </Item>
        </div>
      )}
      <UserBox apiHealthy={apiHealthy} />
    </div>
  );

  return (
    <>
      {!hidden && (
        <aside className="wt-sidebar-frame hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:block lg:w-64">{navContent}</aside>
      )}

      {/* Slides over the page on small screens. */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-[1px]" onClick={close} aria-hidden="true" />
          <aside className="relative z-50 w-72 max-w-[85vw]">{navContent}</aside>
        </div>
      )}
      {sharing && project && (
        <ShareDialog projectId={project.id} projectName={project.name} mayShare={overview?.may_share ?? false} onClose={() => setSharing(false)} />
      )}
    </>
  );
}
