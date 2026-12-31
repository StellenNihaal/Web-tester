import { apiRequest } from './client';

/** A key with which a workflow starts the approved tests of one project. */
export interface CiKey {
  id: number;
  name: string;
  /** The last characters. */
  hint: string;
  created_at: string;
  last_used_at: string | null;
}

const keys = (projectId: number) => `/api/v1/projects/${projectId}/ci-keys`;

export function listCiKeys(projectId: number): Promise<CiKey[]> {
  return apiRequest<CiKey[]>(keys(projectId));
}

/** The key itself comes only with this answer. */
export function createCiKey(projectId: number, name: string): Promise<CiKey & { key: string }> {
  return apiRequest(keys(projectId), { method: 'POST', body: JSON.stringify({ name }) });
}

export function deleteCiKey(projectId: number, id: number): Promise<void> {
  return apiRequest<void>(`${keys(projectId)}/${id}`, { method: 'DELETE' });
}
