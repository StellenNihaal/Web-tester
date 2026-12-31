import { apiRequest } from './client';
import type { EnvironmentType, Project } from './projects';

/** One address of the website of a project. Everything runs on the default one. */
export interface Environment {
  /** null for the default one: it is changed with the project. */
  id: number | null;
  name: string;
  is_default: boolean;
  base_url: string;
  api_base_url: string | null;
  swagger_url: string | null;
  allowed_domains: string[];
  environment_type: EnvironmentType;
  /** live: logged in by hand in the live browser, for example with Google. */
  login: 'password' | 'live' | null;
}

export type EnvironmentPayload = Omit<Environment, 'id' | 'is_default' | 'login'>;

const base = (projectId: number) => `/api/v1/projects/${projectId}/environments`;

/** The default one first. */
export function listEnvironments(projectId: number): Promise<Environment[]> {
  return apiRequest<Environment[]>(base(projectId));
}

export function addEnvironment(projectId: number, payload: EnvironmentPayload): Promise<Environment[]> {
  return apiRequest<Environment[]>(base(projectId), { method: 'POST', body: JSON.stringify(payload) });
}

export function changeEnvironment(projectId: number, id: number, payload: EnvironmentPayload): Promise<Environment[]> {
  return apiRequest<Environment[]>(`${base(projectId)}/${id}`, { method: 'PATCH', body: JSON.stringify(payload) });
}

export function makeDefaultEnvironment(projectId: number, id: number): Promise<Project> {
  return apiRequest<Project>(`${base(projectId)}/${id}/default`, { method: 'POST' });
}

export function deleteEnvironment(projectId: number, id: number): Promise<void> {
  return apiRequest<void>(`${base(projectId)}/${id}`, { method: 'DELETE' });
}
