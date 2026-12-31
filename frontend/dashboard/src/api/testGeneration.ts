import { apiRequest } from './client';

export interface GenerateTestsPayload {
  max_cases: number;
  focus?: string;
}

export interface TestCaseRecord {
  id: number;
  project_id: number;
  /** The crawl this frontend test was generated from. */
  crawl_batch_id?: number | null;
  /** The test batch this test was written in. */
  generation_job_id?: number | null;
  module_type: 'frontend' | 'backend';
  title: string;
  description: string;
  category: string;
  severity: 'critical' | 'high' | 'medium' | 'low';
  target_identifier: string;
  is_destructive: boolean;
  structured_definition: {
    test_case_id?: string;
    priority?: string;
    preconditions?: string[];
    start_url?: string;
    /** Whether a website test starts signed in. */
    session?: 'anonymous' | 'authenticated';
    steps?: Array<Record<string, unknown>>;
    /** The Playwright script that says the same as the steps. It decides what runs. */
    script?: string;
    script_by?: 'ai' | 'ai_corrected' | 'app' | 'user';
    request?: Record<string, unknown>;
    assertions?: Record<string, unknown>;
    /** Why the test is (or is not) marked destructive, in plain words. */
    destructive_reason?: string;
    /** "user" when someone chose it by hand; the automatic check then leaves it alone. */
    destructive_set_by?: string;
  };
  expected_result: string;
  approval_status: 'pending' | 'approved' | 'rejected' | 'invalidated';
  version: number;
  approved_by?: number | null;
  approved_at?: string | null;
  rejection_reason?: string | null;
  created_by_ai: boolean;
  created_at: string;
  updated_at: string;
}

export interface GenerateTestsResponse {
  project_id: number;
  module_type: 'frontend' | 'backend';
  generated_count: number;
  test_cases: TestCaseRecord[];
}

export function generateFrontendTests(
  projectId: number,
  payload: GenerateTestsPayload,
): Promise<GenerateTestsResponse> {
  return apiRequest<GenerateTestsResponse>(`/api/v1/projects/${projectId}/frontend/generate-tests`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function generateBackendTests(projectId: number, payload: GenerateTestsPayload): Promise<GenerateTestsResponse> {
  return apiRequest<GenerateTestsResponse>(`/api/v1/projects/${projectId}/backend/generate-tests`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function listProjectTestCases(
  projectId: number,
  moduleType?: 'frontend' | 'backend',
): Promise<TestCaseRecord[]> {
  const qs = moduleType ? `?module_type=${moduleType}` : '';
  return apiRequest<TestCaseRecord[]>(`/api/v1/projects/${projectId}/test-cases${qs}`);
}
