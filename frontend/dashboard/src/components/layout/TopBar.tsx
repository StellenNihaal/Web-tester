import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Activity, ChevronDown, Loader2, LogOut, Menu, User, XCircle } from 'lucide-react';
import { useAuth } from '../../auth/AuthContext';
import {
  formatJobTypeLabel,
  useBackgroundJobs,
} from '../../context/BackgroundJobsContext';
import { Badge, type BadgeTone } from '../ui/Feedback';
import { Button } from '../ui/Button';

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

function jobRoutePath(jobType: string): string {
  switch (jobType) {
    case 'website_crawl':
      return '/frontend-testing';
    case 'frontend_test_generation':
    case 'backend_test_generation':
      return '/test-cases';
    case 'frontend_execution':
    case 'backend_execution':
      return '/executions';
    default:
      return '/';
  }
}

export function TopBar({ onOpenMobileMenu, apiHealthy }: TopBarProps) {
  const { userEmail, logout } = useAuth();
  const { activeJobs, recentJobs, projectNamesById, cancelJob } = useBackgroundJobs();
  const navigate = useNavigate();
  const [jobsOpen, setJobsOpen] = useState(false);

  const handleLogout = () => {
    logout();
    navigate('/login', { replace: true });
  };

  const activeIdSet = new Set(activeJobs.map((j) => j.id));
  const combinedJobs = [
    ...activeJobs,
    ...recentJobs.filter((j) => !activeIdSet.has(j.id)),
  ].slice(0, 8);

  return (
    <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-slate-200 bg-white/95 px-4 backdrop-blur-xs sm:px-6">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
        >
          <Menu className="h-5 w-5" />
        </button>
        <div className="hidden sm:flex items-center gap-2 text-xs text-slate-500">
          <span className="font-medium text-slate-700">AI Website Testing Platform</span>
          <span>/</span>
          <span>Workspace</span>
        </div>
      </div>

      <div className="flex items-center gap-3">
        <div className="relative">
          <button
            type="button"
            aria-label="Background Jobs"
            onClick={() => setJobsOpen((prev) => !prev)}
            className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors ${
              activeJobs.length > 0
                ? 'border-blue-200 bg-blue-50 text-blue-700 hover:bg-blue-100'
                : 'border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100'
            }`}
          >
            {activeJobs.length > 0 ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <span>
                  {activeJobs.length} Running · {formatJobTypeLabel(activeJobs[0].job_type)} (
                  {activeJobs[0].progress_percent}%)
                </span>
              </>
            ) : (
              <span>Jobs ({recentJobs.length})</span>
            )}
            <ChevronDown className="h-3.5 w-3.5 opacity-70" />
          </button>

          {jobsOpen && (
            <div
              role="region"
              aria-label="Background Jobs Panel"
              className="absolute right-0 mt-2 w-80 sm:w-96 rounded-xl border border-slate-200 bg-white shadow-lg z-40"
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
                  <p className="px-4 py-6 text-center text-xs text-slate-500">
                    No active or recent background jobs.
                  </p>
                ) : (
                  combinedJobs.map((job) => {
                    const projectName =
                      projectNamesById[job.project_id] ?? `Project #${job.project_id}`;
                    const isActive = job.status === 'queued' || job.status === 'running';
                    return (
                      <div key={job.id} className="px-4 py-3 text-xs space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setJobsOpen(false);
                              navigate(jobRoutePath(job.job_type));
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
                              ? job.error_details ?? 'Job failed'
                              : `${job.progress_percent}% · ${job.current_step ?? job.status}`}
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
          <Activity className="h-3.5 w-3.5 text-slate-400" />
          {apiHealthy === true ? (
            <Badge tone="green">API Connected</Badge>
          ) : apiHealthy === false ? (
            <Badge tone="red">API Offline</Badge>
          ) : (
            <Badge tone="neutral">Checking API</Badge>
          )}
        </div>

        <div className="flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 py-1 pl-2 pr-3 text-xs font-medium text-slate-700">
          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-blue-100 text-blue-700">
            <User className="h-3.5 w-3.5" />
          </span>
          <span className="hidden sm:inline">{userEmail ?? 'Guest'}</span>
        </div>

        <Button
          variant="ghost"
          size="sm"
          icon={<LogOut className="h-3.5 w-3.5" />}
          onClick={handleLogout}
          aria-label="Logout"
        >
          <span className="hidden sm:inline">Logout</span>
        </Button>
      </div>
    </header>
  );
}
