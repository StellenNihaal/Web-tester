import { apiRequest } from './client';
import type { TestCaseRecord } from './testGeneration';

export function listReviewTestCases(
  projectId: number,
  filters?: { moduleType?: string; approvalStatus?: string; severity?: string },
): Promise<TestCaseRecord[]> {
  const params = new URLSearchParams();
  if (filters?.moduleType) params.set('module_type', filters.moduleType);
  if (filters?.approvalStatus) params.set('approval_status', filters.approvalStatus);
  if (filters?.severity) params.set('severity', filters.severity);
  const qs = params.toString() ? `?${params.toString()}` : '';
  return apiRequest<TestCaseRecord[]>(
    `/api/v1/projects/${projectId}/test-cases${qs}`,
  );
}

export function getTestCaseById(testCaseId: number): Promise<TestCaseRecord> {
  return apiRequest<TestCaseRecord>(`/api/v1/test-cases/${testCaseId}`);
}

export function updateTestCaseById(
  testCaseId: number,
  payload: Record<string, unknown>,
): Promise<TestCaseRecord> {
  return apiRequest<TestCaseRecord>(`/api/v1/test-cases/${testCaseId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
}

export function approveTestCaseById(
  testCaseId: number,
  confirmDestructive = false,
): Promise<TestCaseRecord> {
  return apiRequest<TestCaseRecord>(`/api/v1/test-cases/${testCaseId}/approve`, {
    method: 'POST',
    body: JSON.stringify({ confirm_destructive: confirmDestructive }),
  });
}

export function rejectTestCaseById(
  testCaseId: number,
  reason?: string,
): Promise<TestCaseRecord> {
  return apiRequest<TestCaseRecord>(`/api/v1/test-cases/${testCaseId}/reject`, {
    method: 'POST',
    body: JSON.stringify({ reason: reason?.trim() || null }),
  });
}

export function batchApproveTestCases(
  projectId: number,
  testCaseIds: number[],
  confirmDestructive = false,
): Promise<{ project_id: number; approved_count: number; approved_ids: number[] }> {
  return apiRequest<{ project_id: number; approved_count: number; approved_ids: number[] }>(
    `/api/v1/projects/${projectId}/test-cases/batch-approve`,
    {
      method: 'POST',
      body: JSON.stringify({
        test_case_ids: testCaseIds,
        confirm_destructive: confirmDestructive,
      }),
    },
  );
}
