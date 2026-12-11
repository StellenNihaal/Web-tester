export interface TestCaseItem {
  id: number;
  project_id: number;
  module_type: 'frontend' | 'backend';
  title: string;
  description: string;
  category: string;
  severity: 'critical' | 'high' | 'medium' | 'low';
  target_identifier: string;
  is_destructive: boolean;
  structured_definition: Record<string, unknown>;
  expected_result: string;
  approval_status: 'pending' | 'approved' | 'rejected' | 'invalidated';
  version: number;
  approved_by?: number | null;
  approved_at?: string | null;
  rejection_reason?: string | null;
  created_by_ai: boolean;
}

export async function fetchTestCases(
  projectId: number,
  moduleType: 'frontend' | 'backend',
  approvalStatus?: string,
): Promise<TestCaseItem[]> {
  const params = new URLSearchParams({ module_type: moduleType });
  if (approvalStatus) params.set('approval_status', approvalStatus);
  const res = await fetch(`/api/api/v1/projects/${projectId}/test-cases?${params.toString()}`);
  if (!res.ok) {
    throw new Error(`Failed to load ${moduleType} test cases (${res.status})`);
  }
  return (await res.json()) as TestCaseItem[];
}

export async function updateTestCase(
  testCaseId: number,
  payload: Record<string, unknown>,
): Promise<TestCaseItem> {
  const res = await fetch(`/api/api/v1/test-cases/${testCaseId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `Failed to update test case (${res.status})`);
  }
  return data as TestCaseItem;
}

export async function approveTestCase(
  testCaseId: number,
  confirmDestructive = false,
): Promise<TestCaseItem> {
  const res = await fetch(`/api/api/v1/test-cases/${testCaseId}/approve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ confirm_destructive: confirmDestructive }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `Failed to approve test case (${res.status})`);
  }
  return data as TestCaseItem;
}

export async function rejectTestCase(testCaseId: number, reason?: string): Promise<TestCaseItem> {
  const res = await fetch(`/api/api/v1/test-cases/${testCaseId}/reject`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason: reason || null }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `Failed to reject test case (${res.status})`);
  }
  return data as TestCaseItem;
}

export async function batchApproveTestCases(
  projectId: number,
  testCaseIds: number[],
  confirmDestructive = false,
): Promise<{ approved_count: number; approved_ids: number[] }> {
  const res = await fetch(`/api/api/v1/projects/${projectId}/test-cases/batch-approve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      test_case_ids: testCaseIds,
      confirm_destructive: confirmDestructive,
    }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `Batch approve failed (${res.status})`);
  }
  return data as { approved_count: number; approved_ids: number[] };
}
