import { apiRequest } from './client';
import { fetchHealthStatus, type HealthStatus } from './health';

export interface ProjectSummary {
  id: number;
  name: string;
  base_url: string;
  environment_type: string;
  target_verified: boolean;
  created_at: string;
  updated_at: string;
}

export interface TestRunSummary {
  id: number;
  project_id: number;
  project_name?: string;
  module_type: string;
  status: string;
  total_tests: number;
  passed_tests: number;
  failed_tests: number;
  error_tests: number;
  test_batch_numbers?: number[];
  created_at: string;
}

interface TestCaseSummary {
  id: number;
  approval_status: string;
}

export interface DashboardMetrics {
  health: HealthStatus | null;
  totalProjects: number;
  discoveredPages: number;
  discoveredEndpoints: number;
  generatedTestCases: number;
  pendingApprovals: number;
  approvedTestCases: number;
  rejectedTestCases: number;
  invalidatedTestCases: number;
  totalExecutions: number;
  passedTests: number;
  failedTests: number;
  errorTests: number;
  recentExecutions: TestRunSummary[];
  recentProjects: ProjectSummary[];
}

export async function fetchDashboardMetrics(): Promise<DashboardMetrics> {
  const [health, projects] = await Promise.all([
    fetchHealthStatus().catch(() => null),
    apiRequest<ProjectSummary[]>('/api/v1/projects'),
  ]);

  const perProject = await Promise.all(
    projects.map(async (project) => {
      const [pages, endpoints, testCases, feRuns, beRuns] = await Promise.all([
        apiRequest<unknown[]>(`/api/v1/projects/${project.id}/frontend/pages`),
        apiRequest<unknown[]>(`/api/v1/projects/${project.id}/backend/endpoints`),
        apiRequest<TestCaseSummary[]>(`/api/v1/projects/${project.id}/test-cases`),
        apiRequest<TestRunSummary[]>(`/api/v1/projects/${project.id}/frontend/runs`),
        apiRequest<TestRunSummary[]>(`/api/v1/projects/${project.id}/backend/runs`),
      ]);
      const runs = [...feRuns, ...beRuns].map((r) => ({
        ...r,
        project_name: project.name,
      }));
      return { pages, endpoints, testCases, runs };
    }),
  );

  let discoveredPages = 0;
  let discoveredEndpoints = 0;
  let generatedTestCases = 0;
  let pendingApprovals = 0;
  let approvedTestCases = 0;
  let rejectedTestCases = 0;
  let invalidatedTestCases = 0;
  let passedTests = 0;
  let failedTests = 0;
  let errorTests = 0;
  const allRuns: TestRunSummary[] = [];

  for (const item of perProject) {
    discoveredPages += item.pages.length;
    discoveredEndpoints += item.endpoints.length;
    generatedTestCases += item.testCases.length;

    for (const tc of item.testCases) {
      if (tc.approval_status === 'pending') pendingApprovals += 1;
      else if (tc.approval_status === 'approved') approvedTestCases += 1;
      else if (tc.approval_status === 'rejected') rejectedTestCases += 1;
      else if (tc.approval_status === 'invalidated') invalidatedTestCases += 1;
    }

    for (const run of item.runs) {
      passedTests += run.passed_tests;
      failedTests += run.failed_tests;
      errorTests += run.error_tests;
      allRuns.push(run);
    }
  }

  allRuns.sort(
    (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
  );

  const recentProjects = [...projects].sort(
    (a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
  );

  return {
    health,
    totalProjects: projects.length,
    discoveredPages,
    discoveredEndpoints,
    generatedTestCases,
    pendingApprovals,
    approvedTestCases,
    rejectedTestCases,
    invalidatedTestCases,
    totalExecutions: allRuns.length,
    passedTests,
    failedTests,
    errorTests,
    recentExecutions: allRuns.slice(0, 8),
    recentProjects: recentProjects.slice(0, 8),
  };
}
