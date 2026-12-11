export interface BugReportItem {
  id: number;
  project_id: number;
  test_result_id: number;
  module_type: 'frontend' | 'backend';
  title: string;
  severity: 'critical' | 'high' | 'medium' | 'low';
  route_or_endpoint: string;
  expected_result: string;
  actual_result: string;
  details_json: Record<string, unknown>;
  status: 'open' | 'acknowledged' | 'resolved';
  created_at: string;
}

export async function fetchBugReports(
  projectId: number,
  filters?: { moduleType?: string; severity?: string; status?: string },
): Promise<BugReportItem[]> {
  const params = new URLSearchParams();
  if (filters?.moduleType) params.set('module_type', filters.moduleType);
  if (filters?.severity) params.set('severity', filters.severity);
  if (filters?.status) params.set('status', filters.status);
  const qs = params.toString() ? `?${params.toString()}` : '';
  const res = await fetch(`/api/api/v1/projects/${projectId}/reports${qs}`);
  if (!res.ok) {
    throw new Error(`Failed to load bug reports (${res.status})`);
  }
  return (await res.json()) as BugReportItem[];
}

export async function updateBugStatus(
  reportId: number,
  status: 'open' | 'acknowledged' | 'resolved',
): Promise<BugReportItem> {
  const res = await fetch(`/api/api/v1/reports/${reportId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status }),
  });
  if (!res.ok) {
    throw new Error(`Failed to update bug status (${res.status})`);
  }
  return (await res.json()) as BugReportItem;
}

export async function requestAiExplanation(reportId: number): Promise<BugReportItem> {
  const res = await fetch(`/api/api/v1/reports/${reportId}/explain`, { method: 'POST' });
  if (!res.ok) {
    throw new Error(`Failed to generate explanation (${res.status})`);
  }
  return (await res.json()) as BugReportItem;
}
