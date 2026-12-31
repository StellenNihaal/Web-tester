import { apiRequest } from './client';

export interface TestRunRecord {
  id: number;
  project_id: number;
  module_type: 'frontend' | 'backend' | 'combined';
  auth_profile_id: number | null;
  browser: string | null;
  viewport_width: number | null;
  viewport_height: number | null;
  /** The environment it was started on; missing for older runs. */
  environment_name?: string | null;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  celery_task_id: string | null;
  total_tests: number;
  passed_tests: number;
  failed_tests: number;
  error_tests: number;
  /** The test batches its tests came from. Empty for old or hand-made tests. */
  test_batch_numbers?: number[];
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
  test_title?: string | null;
  explanation?: string | null;
  /** Passed, but something on the way was not as it should be. */
  with_warnings?: boolean;
  /** passed, failed, error or not_run for each step of the test; empty when it was not recorded. */
  step_outcomes?: string[];
  step_notes?: string[];
  /** Whether the goal of the test was reached, as the AI sees it. */
  review?: { goal_reached: 'yes' | 'no' | 'unsure'; reason: string; evidence: string } | null;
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

/** One test batch on the Execution page, counted by the newest result of each of its tests. */
export interface BatchSummary {
  /** 0: tests that belong to no test batch. */
  number: number;
  test_case_count: number;
  tested: number;
  passed: number;
  failed: number;
  blocked: number;
  with_warnings: number;
  last_run_at: string | null;
  active_run_ids: number[];
}

export interface BatchResults {
  number: number;
  test_case_count: number;
  /** The newest result of each test that was run; running it again replaces it here. */
  results: TestResultRecord[];
  runs: TestRunRecord[];
  active_run_ids: number[];
}

export function listBatchResults(projectId: number, module: 'frontend' | 'backend'): Promise<BatchSummary[]> {
  return apiRequest<BatchSummary[]>(`/api/v1/projects/${projectId}/${module}/batch-results`);
}

export function getBatchResults(
  projectId: number,
  module: 'frontend' | 'backend',
  batchNumber: number,
): Promise<BatchResults> {
  return apiRequest<BatchResults>(`/api/v1/projects/${projectId}/${module}/batch-results/${batchNumber}`);
}

export function listFrontendRuns(projectId: number): Promise<TestRunRecord[]> {
  return apiRequest<TestRunRecord[]>(`/api/v1/projects/${projectId}/frontend/runs`);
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
