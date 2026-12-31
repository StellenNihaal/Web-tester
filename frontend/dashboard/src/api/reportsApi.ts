import { apiRequest } from './client';

export interface SuggestedFix {
  /** "rules" needs no AI; "ai" comes from the AI Explanation. */
  source: 'rules' | 'ai';
  summary: string;
  steps: string[];
  places: { file: string; line: number; reason: string }[];
  change: { file: string; line: number; original: string; fixed: string; diff: string } | null;
}

export interface BugReportRecord {
  id: number;
  project_id: number;
  test_result_id: number;
  module_type: 'frontend' | 'backend';
  title: string;
  severity: 'critical' | 'high' | 'medium' | 'low';
  route_or_endpoint: string;
  expected_result: string;
  actual_result: string;
  details_json: {
    classification?: string;
    confirmed_execution?: boolean;
    route?: string;
    description?: string;
    screenshot_artifact_id?: number | null;
    video_artifact_id?: number | null;
    trace_artifact_id?: number | null;
    console_errors?: string[];
    network_errors?: Array<Record<string, unknown>>;
    http_method?: string;
    endpoint?: string;
    request?: Record<string, unknown>;
    response?: Record<string, unknown>;
    expected_status_codes?: number[];
    actual_status_code?: number | null;
    validation_failure?: string | null;
    response_time_ms?: number | null;
    ai_assisted_explanation?: string;
    suggested_fix?: SuggestedFix;
  };
  status: 'open' | 'acknowledged' | 'resolved';
  /** Why it is a confirmed bug; null while it is only a possible one. */
  confirmation?: string | null;
  created_at: string;
}

export function listProjectReports(
  projectId: number,
  filters?: { moduleType?: string; severity?: string; status?: string },
): Promise<BugReportRecord[]> {
  const params = new URLSearchParams();
  if (filters?.moduleType) params.set('module_type', filters.moduleType);
  if (filters?.severity) params.set('severity', filters.severity);
  if (filters?.status) params.set('status', filters.status);
  const qs = params.toString() ? `?${params.toString()}` : '';
  return apiRequest<BugReportRecord[]>(`/api/v1/projects/${projectId}/reports${qs}`);
}

export function getReportById(reportId: number): Promise<BugReportRecord> {
  return apiRequest<BugReportRecord>(`/api/v1/reports/${reportId}`);
}

export function updateReportStatus(
  reportId: number,
  status: 'open' | 'acknowledged' | 'resolved',
): Promise<BugReportRecord> {
  return apiRequest<BugReportRecord>(`/api/v1/reports/${reportId}`, {
    method: 'PATCH',
    body: JSON.stringify({ status }),
  });
}

export function explainReport(reportId: number): Promise<BugReportRecord> {
  return apiRequest<BugReportRecord>(`/api/v1/reports/${reportId}/explain`, {
    method: 'POST',
  });
}

export async function fetchAuthorizedBlob(apiPath: string): Promise<Blob> {
  const normalized = apiPath.startsWith('/api/api/') ? apiPath : `/api${apiPath}`;
  const response = await fetch(normalized, { credentials: 'include' });
  if (!response.ok) {
    throw new Error(`Unable to fetch protected resource (${response.status})`);
  }
  return response.blob();
}

export interface ExecutionTiming {
  queue_wait_ms: number | null;
  overall_execution_duration_ms: number | null;
  sum_test_durations_ms: number | null;
  browser_and_overhead_ms: number | null;
}

export interface ExecutionSummary {
  execution_id: number;
  project_id: number;
  project_name: string;
  website_url: string;
  environment: string;
  execution_type: 'frontend' | 'backend' | 'combined';
  queued_at?: string | null;
  start_time: string | null;
  end_time: string | null;
  total_duration_ms: number | null;
  timing?: ExecutionTiming;
  overall_status: string;
}

export interface TestStatistics {
  total_test_cases: number;
  executed_test_cases: number;
  passed_tests: number;
  passed_with_warnings_tests?: number;
  failed_tests: number;
  blocked_tests: number;
  skipped_tests: number;
  inconclusive_tests: number;
  infrastructure_errors?: number;
  confirmed_bugs?: number;
  suspected_failures?: number;
  pass_percentage: number;
  warning_percentage?: number;
  failure_percentage: number;
}

export interface RedactedEvidenceItem {
  id: number;
  artifact_type: string;
  file_path: string;
  mime_type: string;
  size_bytes: number;
  download_url: string;
  created_at: string;
}

export interface ExecutionEvidenceBundle {
  screenshots: RedactedEvidenceItem[];
  videos: RedactedEvidenceItem[];
  traces: RedactedEvidenceItem[];
  console_logs: unknown[];
  network_errors: Array<Record<string, unknown>>;
  api_request: Record<string, unknown> | null;
  api_response: Record<string, unknown> | null;
}

export interface ExecutionTestCaseResult {
  test_result_id: number;
  test_case_id: number;
  test_code: string | null;
  test_title: string;
  test_description?: string | null;
  test_type: 'frontend' | 'backend';
  priority: string | null;
  execution_status: 'passed' | 'failed' | 'blocked' | 'skipped' | 'passed_with_warnings' | string;
  execution_state?: 'QUEUED' | 'RUNNING' | 'COMPLETED' | 'CANCELLED' | 'EXECUTION_ERROR' | string;
  functional_outcome?: 'PASSED' | 'FAILED' | 'PASSED_WITH_WARNINGS' | 'INCONCLUSIVE' | string;
  bug_classification?:
    | 'CONFIRMED_BUG'
    | 'POTENTIAL_BUG'
    | 'BLOCKED'
    | 'INFRASTRUCTURE_ERROR'
    | 'TEST_DEFINITION_ERROR'
    | 'INCONCLUSIVE'
    | string
    | null;
  failure_category?: string;
  error_code?: string | null;
  original_exception?: string | null;
  confidence?: string | null;
  classification_evidence?: string | null;
  reproduction_count?: number | null;
  timing_breakdown?: {
    navigation_ms?: number;
    steps_ms?: number;
    step_timings?: Array<{ step: number; action?: string; duration_ms: number }>;
  } | null;
  relevant_action?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
  preconditions: string[];
  test_steps: Array<Record<string, unknown>>;
  /** passed, failed, error or not_run for each of test_steps; empty when it was not recorded. */
  step_outcomes?: string[];
  /** What the tool decided by itself during each step; empty when nothing was decided. */
  step_notes?: string[];
  expected_result: string;
  actual_result: string | null;
  error_message: string | null;
  explanation?: string | null;
  execution_duration_ms: number | null;
  related_target: string;
  screenshot_references?: string[];
  video_reference?: string | null;
  trace_reference?: string | null;
  evidence: ExecutionEvidenceBundle;
}

export interface ConfirmedBugSummary {
  bug_id: number;
  test_result_id: number;
  test_case_id: number;
  title: string;
  severity: string;
  classification: string | null;
  description: string | null;
  expected_behavior: string;
  actual_behavior: string;
  failure_reason: string | null;
  explanation?: string | null;
  related_target: string;
  status: string;
}

export interface SuspectedFailureSummary {
  test_result_id: number;
  test_case_id: number;
  test_title: string;
  execution_status: string;
  expected_behavior: string;
  actual_behavior: string | null;
  failure_reason: string | null;
  explanation?: string | null;
  related_target: string;
  note: string;
}

export interface BugAndFailureSection {
  failed_test_cases: ExecutionTestCaseResult[];
  confirmed_bugs: ConfirmedBugSummary[];
  suspected_failures: SuspectedFailureSummary[];
}

export interface ExecutionReportResponse {
  summary: ExecutionSummary;
  statistics: TestStatistics;
  test_case_results: ExecutionTestCaseResult[];
  bugs_and_failures: BugAndFailureSection;
  generated_at: string;
}

export interface ExecutionReportListItem {
  execution_id: number;
  project_id: number;
  project_name: string;
  execution_type: 'frontend' | 'backend' | 'combined';
  overall_status: string;
  total_test_cases: number;
  passed_tests: number;
  failed_tests: number;
  blocked_tests: number;
  pass_percentage: number;
  confirmed_bugs_count: number;
  start_time: string | null;
  end_time: string | null;
  total_duration_ms: number | null;
}

export function listProjectExecutionReports(
  projectId: number,
  filters?: {
    status?: string;
    executionType?: string;
    dateFrom?: string;
    dateTo?: string;
  },
): Promise<ExecutionReportListItem[]> {
  const params = new URLSearchParams();
  if (filters?.status) params.set('status', filters.status);
  if (filters?.executionType) params.set('execution_type', filters.executionType);
  if (filters?.dateFrom) params.set('date_from', filters.dateFrom);
  if (filters?.dateTo) params.set('date_to', filters.dateTo);
  const qs = params.toString() ? `?${params.toString()}` : '';
  return apiRequest<ExecutionReportListItem[]>(
    `/api/v1/projects/${projectId}/execution-reports${qs}`,
  );
}

export function generateExecutionReport(runId: number): Promise<ExecutionReportResponse> {
  return apiRequest<ExecutionReportResponse>(`/api/v1/runs/${runId}/report`, {
    method: 'POST',
  });
}

export function getExecutionReport(runId: number): Promise<ExecutionReportResponse> {
  return apiRequest<ExecutionReportResponse>(`/api/v1/runs/${runId}/report`);
}

export function getExecutionReportResults(
  runId: number,
  status?: string,
): Promise<ExecutionTestCaseResult[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : '';
  return apiRequest<ExecutionTestCaseResult[]>(`/api/v1/runs/${runId}/report/results${qs}`);
}
