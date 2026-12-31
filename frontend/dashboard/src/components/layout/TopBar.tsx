import { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  ChevronDown,
  ChevronRight,
  ListTodo,
  Loader2,
  LogOut,
  Menu,
  Palette,
  Settings,
  User,
  XCircle,
} from 'lucide-react';
import { useAuth } from '../../auth/AuthContext';
import { formatJobTypeLabel, jobStepText, useBackgroundJobs } from '../../context/BackgroundJobsContext';
import { testBatchName } from '../testing/grouping';
import { testingPath, type TestingStep } from '../testing/testingPaths';
import { Badge, type BadgeTone } from '../ui/Feedback';
import { Button } from '../ui/Button';
import { THEMES, useTheme, type ThemeName } from '../../theme';

export interface TopBarProps {
  onOpenMobileMenu: () => void;
  apiHealthy?: boolean | null;
}

function jobStatusTone(status: string): BadgeTone {
  switch (status) {
    case 'completed':
      return 'green';
    case 'running':
      return 'blue';
    case 'queued':
      return 'amber';
    case 'failed':
      return 'red';
    default:
      return 'neutral';
  }
}

function jobRoutePath(jobType: string, projectId: number): string {
  if (jobType === 'seo_check') return `/seo-testing?project=${projectId}`;
  let step: TestingStep = 'setup';
  if (jobType.endsWith('_test_generation')) step = 'test-cases';
  else if (jobType.endsWith('_execution')) step = 'execution';
  return testingPath(jobType.startsWith('backend') ? 'backend' : 'frontend', step, { projectId });
}

const PAGE_NAMES: Record<string, string> = {
  projects: 'Projects',
  settings: 'Settings',
  'frontend-testing': 'Frontend Testing',
  'backend-testing': 'Backend Testing',
  'seo-testing': 'SEO Testing',
  'test-cases': 'Test Cases',
  execution: 'Execution',
  reports: 'Reports',
  bugs: 'Bug Reports',
};

/** Where the user is, e.g. Frontend Testing > Execution > Details. */
function pageTrail(pathname: string): string[] {
  const parts = pathname.split('/').filter(Boolean);
  if (parts.length === 0) return ['Dashboard'];
  return parts.flatMap((part, i) => {
    if (part === 'batch') return [];
    if (parts[i - 1] === 'batch') return [testBatchName(Number(part))];
    return [PAGE_NAMES[part] ?? 'Details'];
  });
}

export function TopBar({ onOpenMobileMenu, apiHealthy }: TopBarProps) {
  const { userEmail, logout } = useAuth();
  const { activeJobs, recentJobs, projectNamesById, cancelJob } = useBackgroundJobs();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const trail = pageTrail(pathname);
  const [jobsOpen, setJobsOpen] = useState(false);
  const [theme, setTheme] = useTheme();

  const handleLogout = () => {
    logout();
    navigate('/login', { replace: true });
  };

  const activeIdSet = new Set(activeJobs.map((j) => j.id));
  const combinedJobs = [...activeJobs, ...recentJobs.filter((j) => !activeIdSet.has(j.id))].slice(0, 8);

  return (
    <header className="wt-topbar sticky top-0 z-20 flex h-14 items-center justify-between gap-3 border-b border-slate-200 bg-white/95 px-4 backdrop-blur-xs sm:px-6 lg:px-8">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
        >
          <Menu className="h-5 w-5" />
        </button>
        <div aria-label="You are here" className="hidden items-center gap-1.5 text-sm text-slate-500 md:flex">
          {trail.map((name, index) => (
            <span key={name} className="flex items-center gap-1.5 whitespace-nowrap">
              {index > 0 && <ChevronRight className="h-3.5 w-3.5 text-slate-300" />}
              <span className={index === trail.length - 1 ? 'font-medium text-slate-800' : ''}>{name}</span>
            </span>
          ))}
        </div>
      </div>

      <div className="flex items-center gap-3">
        <div className="relative">
          <button
            type="button"
            aria-label="Background Jobs"
            onClick={() => setJobsOpen((prev) => !prev)}
            aria-expanded={jobsOpen}
            className={`flex h-8 items-center gap-1.5 whitespace-nowrap rounded-lg border px-2.5 text-xs font-medium transition-colors ${
              activeJobs.length > 0
                ? 'border-blue-200 bg-blue-50 text-blue-700 hover:bg-blue-100'
                : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
            }`}
          >
            {activeJobs.length > 0 ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <span>
                  {activeJobs.length} Running
                  <span className="hidden lg:inline">
                    {' '}
                    · {formatJobTypeLabel(activeJobs[0].job_type)} ({activeJobs[0].progress_percent}%)
                  </span>
                </span>
              </>
            ) : (
              <>
                <ListTodo className="h-3.5 w-3.5" />
                <span>Jobs</span>
              </>
            )}
            <ChevronDown className="h-3.5 w-3.5 opacity-70" />
          </button>

          {jobsOpen && (
            <div
              role="region"
              aria-label="Background Jobs Panel"
              className="wt-popover absolute right-0 z-40 mt-2 w-80 max-w-[calc(100vw-2rem)] rounded-xl border border-slate-200 bg-white shadow-xl sm:w-96"
            >
              <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
                <span className="text-xs font-semibold text-slate-900">
                  Background Jobs ({activeJobs.length} active)
                </span>
                <button
                  type="button"
                  onClick={() => setJobsOpen(false)}
                  className="text-xs text-slate-500 hover:text-slate-900"
                >
                  Close
                </button>
              </div>
              <div className="max-h-96 divide-y divide-slate-100 overflow-y-auto">
                {combinedJobs.length === 0 ? (
                  <p className="px-4 py-6 text-center text-xs text-slate-500">No active or recent background jobs.</p>
                ) : (
                  combinedJobs.map((job) => {
                    const projectName = projectNamesById[job.project_id] ?? `Project #${job.project_id}`;
                    const isActive = job.status === 'queued' || job.status === 'running';
                    return (
                      <div key={job.id} className="px-4 py-3 text-xs space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setJobsOpen(false);
                              navigate(jobRoutePath(job.job_type, job.project_id));
                            }}
                            className="font-semibold text-slate-900 hover:text-blue-600 text-left"
                          >
                            {formatJobTypeLabel(job.job_type)} · {projectName}
                          </button>
                          <Badge tone={jobStatusTone(job.status)}>{job.status}</Badge>
                        </div>

                        {isActive && (
                          <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                            <div
                              className="h-full bg-blue-600 transition-all"
                              style={{ width: `${job.progress_percent}%` }}
                            />
                          </div>
                        )}

                        <div className="flex items-center justify-between gap-2 text-[11px] text-slate-500">
                          <span className="truncate">
                            {job.status === 'failed'
                              ? (job.error_details ?? 'Job failed')
                              : `${job.progress_percent}% · ${jobStepText(job, activeJobs)}`}
                          </span>
                          {isActive && (
                            <button
                              type="button"
                              onClick={() => void cancelJob(job.id)}
                              className="shrink-0 inline-flex items-center gap-1 text-red-600 hover:underline"
                            >
                              <XCircle className="h-3 w-3" /> Cancel
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <span
            className={`h-2 w-2 rounded-full ${
              apiHealthy === true ? 'bg-emerald-500' : apiHealthy === false ? 'bg-red-500' : 'bg-slate-300'
            }`}
          />
          <span
            className={`text-xs ${apiHealthy === false ? 'font-semibold text-red-700' : 'hidden text-slate-500 sm:inline'}`}
          >
            {apiHealthy === true ? 'API Connected' : apiHealthy === false ? 'API Offline' : 'Checking API'}
          </span>
        </div>

        <label
          title="Change the look of the dashboard"
          className="wt-look flex h-8 items-center gap-1.5 rounded-lg px-2 text-xs font-medium text-slate-600 hover:bg-slate-100"
        >
          <Palette className="h-3.5 w-3.5" aria-hidden />
          <span className="sr-only">Look</span>
          <select
            aria-label="Look"
            value={theme}
            onChange={(e) => setTheme(e.target.value as ThemeName)}
            className="cursor-pointer bg-transparent text-xs font-medium text-slate-700 focus:outline-none"
          >
            {THEMES.map((t) => (
              <option key={t.name} value={t.name}>
                {t.label}
              </option>
            ))}
          </select>
        </label>

        <Link
          to="/settings"
          aria-label="Settings"
          title="Open settings"
          className="flex items-center gap-2 rounded-lg py-1 pl-1 pr-2 text-xs font-medium text-slate-700 hover:bg-slate-100"
        >
          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-blue-100 text-blue-700">
            <User className="h-3.5 w-3.5" />
          </span>
          <span className="hidden max-w-48 truncate lg:inline">{userEmail ?? 'Guest'}</span>
          <Settings className="h-3.5 w-3.5 text-slate-400" />
        </Link>

        <Button
          variant="ghost"
          size="sm"
          icon={<LogOut className="h-3.5 w-3.5" />}
          onClick={handleLogout}
          aria-label="Logout"
        >
          <span className="hidden lg:inline">Logout</span>
        </Button>
      </div>
    </header>
  );
}
