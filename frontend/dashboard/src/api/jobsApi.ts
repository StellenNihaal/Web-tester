import { apiRequest } from './client';

export type BackgroundJobType =
  | 'website_crawl'
  | 'frontend_test_generation'
  | 'backend_test_generation'
  | 'frontend_execution'
  | 'backend_execution'
  | 'api_capture'
  | 'seo_check'
  | 'code_analysis';

export type BackgroundJobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';

export interface BackgroundJob {
  id: number;
  project_id: number;
  user_id: number;
  job_type: BackgroundJobType;
  status: BackgroundJobStatus;
  progress_percent: number;
  current_step: string | null;
  celery_task_id: string | null;
  result_reference: Record<string, unknown> | null;
  error_details: string | null;
  /** The tests a run job runs; empty for other jobs. */
  test_case_ids?: number[];
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

/** What the crawler reports about signing in, in a crawl job's result_reference. */
export interface CrawlAuthentication {
  status:
    | 'signed_in'
    | 'signed_up'
    | 'verification_required'
    | 'login_failed'
    | 'signup_failed'
    | 'skipped'
    | 'not_available';
  message: string;
  signed_in_pages: number;
}

export interface BackgroundJobResult<T = unknown> {
  job: BackgroundJob;
  data: T;
}

export function enqueueCrawlJob(
  projectId: number,
  payload: {
    start_url?: string;
    /** The crawler stops by itself; the three limits are then not needed. */
    auto_limits: boolean;
    max_depth?: number;
    max_pages?: number;
    timeout_ms?: number;
    browser: 'chromium';
    viewport_width: number;
    viewport_height: number;
    auth_mode?: 'none' | 'auto';
    auth_profile_id?: number | null;
    confirm_production_signup?: boolean;
    generate_tests?: boolean;
    /** Continue with an SEO check of the found pages. */
    check_seo?: boolean;
    suggest_texts?: boolean;
  },
): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/projects/${projectId}/jobs/discover`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function enqueueApiCaptureJob(
  projectId: number,
  payload: { start_url?: string; max_depth: number; max_pages: number; timeout_ms: number },
): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/projects/${projectId}/jobs/capture-apis`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function enqueueFrontendGenJob(
  projectId: number,
  payload: { max_cases: number; focus?: string | null; crawl_batch_id?: number },
): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/projects/${projectId}/jobs/generate-frontend`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function enqueueBackendGenJob(
  projectId: number,
  payload: { max_cases: number; focus?: string | null },
): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/projects/${projectId}/jobs/generate-backend`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function enqueueFrontendRunJob(
  projectId: number,
  payload: {
    test_case_ids: number[];
    browser: 'chromium';
    viewport_width: number;
    viewport_height: number;
    auth_profile_id: number | null;
    confirm_destructive: boolean;
    async_mode?: boolean;
  },
): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/projects/${projectId}/jobs/run-frontend`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function enqueueBackendRunJob(
  projectId: number,
  payload: {
    test_case_ids: number[];
    auth_profile_id: number | null;
    confirm_destructive: boolean;
    async_mode?: boolean;
  },
): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/projects/${projectId}/jobs/run-backend`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function listActiveJobs(): Promise<BackgroundJob[]> {
  return apiRequest<BackgroundJob[]>('/api/v1/jobs/active');
}

export function getJobStatus(jobId: number): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/jobs/${jobId}`);
}

export function listProjectJobs(projectId: number, limit = 20): Promise<BackgroundJob[]> {
  return apiRequest<BackgroundJob[]>(`/api/v1/projects/${projectId}/jobs?limit=${limit}`);
}

export function getJobResult<T = unknown>(jobId: number): Promise<BackgroundJobResult<T>> {
  return apiRequest<BackgroundJobResult<T>>(`/api/v1/jobs/${jobId}/result`);
}

export function cancelJob(jobId: number): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/jobs/${jobId}/cancel`, {
    method: 'POST',
  });
}
