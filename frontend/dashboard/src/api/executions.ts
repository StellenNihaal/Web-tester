import { apiRequest } from './client';

export interface TestRunRecord {
  id: number;
  project_id: number;
  module_type: 'frontend' | 'backend' | 'combined';
  auth_profile_id: number | null;
  browser: string | null;
  viewport_width: number | null;
  viewport_height: number | null;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  celery_task_id: string | null;
  total_tests: number;
  passed_tests: number;
  failed_tests: number;
  error_tests: number;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface EvidenceArtifactRecord {
  id: number;
  test_result_id: number;
  artifact_type: 'screenshot' | 'video' | 'trace' | 'log';
  file_path: string;
  mime_type: string;
  size_bytes: number;
  created_at: string;
}

export interface TestResultRecord {
  id: number;
  test_run_id: number;
  test_case_id: number;
  status: 'passed' | 'failed' | 'error' | 'skipped';
  duration_ms: number | null;
  actual_result: string | null;
  error_description: string | null;
  http_status_code: number | null;
  response_time_ms: number | null;
  console_errors: string[] | null;
  network_errors: Array<Record<string, unknown>> | null;
  redacted_request: Record<string, unknown> | null;
  response_snapshot: Record<string, unknown> | null;
  executed_at: string;
  artifacts: EvidenceArtifactRecord[];
}

export interface FrontendRunPayload {
  test_case_ids: number[];
  browser: 'chromium';
  viewport_width: number;
  viewport_height: number;
  auth_profile_id?: number | null;
  confirm_destructive: boolean;
  async_mode: boolean;
}

export interface BackendRunPayload {
  test_case_ids: number[];
  auth_profile_id?: number | null;
  confirm_destructive: boolean;
  async_mode: boolean;
}

export function startFrontendRun(
  projectId: number,
  payload: FrontendRunPayload,
): Promise<TestRunRecord> {
  return apiRequest<TestRunRecord>(`/api/v1/projects/${projectId}/frontend/runs`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function listFrontendRuns(projectId: number): Promise<TestRunRecord[]> {
  return apiRequest<TestRunRecord[]>(`/api/v1/projects/${projectId}/frontend/runs`);
}

export function startBackendRun(
  projectId: number,
  payload: BackendRunPayload,
): Promise<TestRunRecord> {
  return apiRequest<TestRunRecord>(`/api/v1/projects/${projectId}/backend/runs`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function listBackendRuns(projectId: number): Promise<TestRunRecord[]> {
  return apiRequest<TestRunRecord[]>(`/api/v1/projects/${projectId}/backend/runs`);
}

export function getRunById(runId: number): Promise<TestRunRecord> {
  return apiRequest<TestRunRecord>(`/api/v1/runs/${runId}`);
}

export function getRunResults(runId: number): Promise<TestResultRecord[]> {
  return apiRequest<TestResultRecord[]>(`/api/v1/runs/${runId}/results`);
}

export function cancelRun(runId: number): Promise<TestRunRecord> {
  return apiRequest<TestRunRecord>(`/api/v1/runs/${runId}/cancel`, {
    method: 'POST',
  });
}
