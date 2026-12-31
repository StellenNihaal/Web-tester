import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  cancelJob as cancelJobApi,
  getJobStatus,
  listActiveJobs,
  listProjectJobs,
  type BackgroundJob,
} from '../api/jobsApi';
import { listProjects } from '../api/projects';
import { useAuth } from '../auth/AuthContext';
import { useToast } from '../components/ui/Toast';

const NOTIFIED_STORAGE_KEY = 'wt_notified_job_events';

function loadNotifiedSet(): Set<string> {
  try {
    const raw = window.sessionStorage.getItem(NOTIFIED_STORAGE_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? new Set(parsed.map(String)) : new Set();
  } catch {
    return new Set();
  }
}

function saveNotifiedSet(set: Set<string>): void {
  try {
    const recent = Array.from(set).slice(-60);
    window.sessionStorage.setItem(NOTIFIED_STORAGE_KEY, JSON.stringify(recent));
  } catch {
    // Ignore storage quota errors
  }
}

const JOB_NAMES: Record<string, string> = {
  website_crawl: 'the crawl',
  frontend_test_generation: 'the test writing',
  backend_test_generation: 'the test writing',
  frontend_execution: 'the test run',
  backend_execution: 'the test run',
  api_capture: 'the API capture',
  seo_check: 'the SEO check',
  code_analysis: 'the code analysis',
};

/**
 * What a job is doing, in words. The worker does one job at a time, so a waiting job says which one it waits for
 * instead of a bare "Queued" at 0%.
 */
export function jobStepText(job: BackgroundJob, activeJobs: BackgroundJob[]): string {
  if (job.status !== 'queued') return job.current_step ?? job.status;
  const busy = activeJobs.find((j) => j.id !== job.id && j.status === 'running');
  if (!busy) return 'Waiting to start';
  return `Waiting for ${JOB_NAMES[busy.job_type] ?? `job #${busy.id}`} (job #${busy.id}) to finish. One job runs at a time; this one starts right after.`;
}

export function formatJobTypeLabel(jobType: string): string {
  switch (jobType) {
    case 'website_crawl':
      return 'Website Crawl';
    case 'frontend_test_generation':
      return 'Frontend AI Generation';
    case 'backend_test_generation':
      return 'Backend AI Generation';
    case 'frontend_execution':
      return 'Frontend Execution';
    case 'backend_execution':
      return 'Backend Execution';
    case 'api_capture':
      return 'API Capture';
    case 'seo_check':
      return 'SEO Check';
    case 'code_analysis':
      return 'Code Analysis';
    default:
      return jobType;
  }
}

interface BackgroundJobsContextValue {
  activeJobs: BackgroundJob[];
  recentJobs: BackgroundJob[];
  projectNamesById: Record<number, string>;
  lastFinishedJob: BackgroundJob | null;
  trackJob: (job: BackgroundJob) => void;
  refreshActiveJobs: () => Promise<void>;
  cancelJob: (jobId: number) => Promise<void>;
}

const BackgroundJobsContext = createContext<BackgroundJobsContextValue | null>(null);

export function BackgroundJobsProvider({ children }: { children: ReactNode }) {
  const { isAuthenticated } = useAuth();
  const { showToast } = useToast();
  const [activeJobs, setActiveJobs] = useState<BackgroundJob[]>([]);
  const [recentJobs, setRecentJobs] = useState<BackgroundJob[]>([]);
  const [projectNamesById, setProjectNamesById] = useState<Record<number, string>>({});
  const [lastFinishedJob, setLastFinishedJob] = useState<BackgroundJob | null>(null);
  const [isVisible, setIsVisible] = useState<boolean>(() =>
    typeof document !== 'undefined' ? document.visibilityState !== 'hidden' : true,
  );

  const trackedIdsRef = useRef<Set<number>>(new Set());
  const notifiedRef = useRef<Set<string>>(loadNotifiedSet());
  const initializedRef = useRef<boolean>(false);

  const notifyOnce = useCallback(
    (
      job: BackgroundJob,
      eventStatus: 'started' | 'completed' | 'failed' | 'cancelled',
      title: string,
      message: string,
      variant: 'info' | 'success' | 'warning' | 'error',
    ) => {
      const key = `${job.id}:${eventStatus}`;
      if (notifiedRef.current.has(key)) return;
      notifiedRef.current.add(key);
      saveNotifiedSet(notifiedRef.current);
      // A conversation shows the jobs it starts itself.
      if (eventStatus === 'started' && window.location.pathname.startsWith('/chat/')) return;
      showToast({ title, message, variant });
    },
    [showToast],
  );

  const loadRecentAndProjects = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const projects = await listProjects();
      const map: Record<number, string> = {};
      for (const p of projects) map[p.id] = p.name;
      setProjectNamesById(map);

      if (projects.length === 0) {
        setRecentJobs([]);
        return;
      }
      const batches = await Promise.all(
        projects.slice(0, 8).map((p) => listProjectJobs(p.id, 5).catch(() => [] as BackgroundJob[])),
      );
      const merged = batches
        .flat()
        .sort((a, b) => b.id - a.id)
        .slice(0, 12);
      setRecentJobs(merged);
    } catch {
      // Ignore transient errors
    }
  }, [isAuthenticated]);

  const refreshActiveJobs = useCallback(async () => {
    if (!isAuthenticated) {
      setActiveJobs([]);
      return;
    }
    try {
      const currentActive = await listActiveJobs();
      const activeIdSet = new Set(currentActive.map((j) => j.id));

      const finishedIds = Array.from(trackedIdsRef.current).filter((id) => !activeIdSet.has(id));
      let anyFinished = false;
      for (const finishedId of finishedIds) {
        trackedIdsRef.current.delete(finishedId);
        anyFinished = true;
        try {
          const finalJob = await getJobStatus(finishedId);
          setLastFinishedJob(finalJob);
          const label = formatJobTypeLabel(finalJob.job_type);
          if (finalJob.status === 'completed') {
            notifyOnce(
              finalJob,
              'completed',
              `${label} completed`,
              finalJob.current_step ?? `Job #${finalJob.id} finished.`,
              'success',
            );
          } else if (finalJob.status === 'failed') {
            notifyOnce(
              finalJob,
              'failed',
              `${label} failed`,
              finalJob.error_details ?? `Job #${finalJob.id} failed.`,
              'error',
            );
          } else if (finalJob.status === 'cancelled') {
            notifyOnce(finalJob, 'cancelled', `${label} cancelled`, `Job #${finalJob.id} was cancelled.`, 'info');
          }
        } catch {
          // Ignore transient fetch errors
        }
      }

      for (const j of currentActive) {
        if (initializedRef.current && !trackedIdsRef.current.has(j.id)) {
          notifyOnce(
            j,
            'started',
            `${formatJobTypeLabel(j.job_type)} started`,
            `Job #${j.id} is running in the background.`,
            'info',
          );
        }
        trackedIdsRef.current.add(j.id);
      }
      initializedRef.current = true;
      setActiveJobs(currentActive);

      if (anyFinished) {
        void loadRecentAndProjects();
      }
    } catch {
      // Ignore offline polling error
    }
  }, [isAuthenticated, notifyOnce, loadRecentAndProjects]);

  useEffect(() => {
    const onVisibilityChange = () => {
      const visible = document.visibilityState !== 'hidden';
      setIsVisible(visible);
      if (visible && isAuthenticated) {
        void refreshActiveJobs();
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => document.removeEventListener('visibilitychange', onVisibilityChange);
  }, [isAuthenticated, refreshActiveJobs]);

  useEffect(() => {
    if (!isAuthenticated) {
      setActiveJobs([]);
      setRecentJobs([]);
      trackedIdsRef.current.clear();
      initializedRef.current = false;
      return;
    }
    void refreshActiveJobs();
    void loadRecentAndProjects();
  }, [isAuthenticated, refreshActiveJobs, loadRecentAndProjects]);

  useEffect(() => {
    if (!isAuthenticated || !isVisible || activeJobs.length === 0) return;
    const timer = window.setInterval(() => {
      void refreshActiveJobs();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [isAuthenticated, isVisible, activeJobs.length, refreshActiveJobs]);

  const trackJob = useCallback(
    (job: BackgroundJob) => {
      if (job.status === 'queued' || job.status === 'running') {
        trackedIdsRef.current.add(job.id);
        notifyOnce(
          job,
          'started',
          `${formatJobTypeLabel(job.job_type)} started`,
          `Job #${job.id} queued — you can navigate safely.`,
          'info',
        );
        setActiveJobs((prev) => {
          const filtered = prev.filter((item) => item.id !== job.id);
          return [job, ...filtered];
        });
      } else {
        setLastFinishedJob(job);
      }
      setRecentJobs((prev) => {
        const filtered = prev.filter((item) => item.id !== job.id);
        return [job, ...filtered].slice(0, 12);
      });
    },
    [notifyOnce],
  );

  const cancelJob = useCallback(
    async (jobId: number) => {
      const updated = await cancelJobApi(jobId);
      trackedIdsRef.current.delete(jobId);
      setActiveJobs((prev) => prev.filter((j) => j.id !== jobId));
      setRecentJobs((prev) => [updated, ...prev.filter((j) => j.id !== jobId)].slice(0, 12));
      setLastFinishedJob(updated);
      notifyOnce(
        updated,
        'cancelled',
        `${formatJobTypeLabel(updated.job_type)} cancelled`,
        `Background job #${jobId} was cancelled.`,
        'info',
      );
    },
    [notifyOnce],
  );

  return (
    <BackgroundJobsContext.Provider
      value={{
        activeJobs,
        recentJobs,
        projectNamesById,
        lastFinishedJob,
        trackJob,
        refreshActiveJobs,
        cancelJob,
      }}
    >
      {children}
    </BackgroundJobsContext.Provider>
  );
}

export function useBackgroundJobs(): BackgroundJobsContextValue {
  const ctx = useContext(BackgroundJobsContext);
  if (!ctx) {
    throw new Error('useBackgroundJobs must be used inside BackgroundJobsProvider');
  }
  return ctx;
}
