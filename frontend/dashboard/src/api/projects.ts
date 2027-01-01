import { apiRequest } from './client';

export type EnvironmentType = 'staging' | 'qa' | 'sandbox' | 'production';

export interface Project {
  id: number;
  owner_id: number;
  name: string;
  base_url: string;
  api_base_url: string | null;
  swagger_url: string | null;
  allowed_domains: string[];
  environment_type: EnvironmentType;
  target_verified: boolean;
  signup_email?: string | null;
  /** New tests that are likely to find a bug, and change no data, run as soon as they are written. */
  auto_run_new_tests?: boolean;
  /** Wishes and facts for the AI. */
  extra_instructions?: string | null;
  /** Off: every test logs in for itself. */
  login_once_per_run?: boolean;
  /** The browser size, see components/settings/devices.ts. */
  device?: string;
  environment_name?: string;
  /** An id of GET /ai/models. Null: automatic. */
  ai_model?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectCreatePayload {
  name: string;
  base_url: string;
  api_base_url?: string | null;
  swagger_url?: string | null;
  allowed_domains?: string[];
  environment_type: EnvironmentType;
  signup_email?: string | null;
}

export type ProjectUpdatePayload = Partial<ProjectCreatePayload> &
  Partial<Pick<Project, 'auto_run_new_tests' | 'extra_instructions' | 'login_once_per_run' | 'device' | 'environment_name' | 'ai_model'>>;

export function listProjects(): Promise<Project[]> {
  return apiRequest<Project[]>('/api/v1/projects');
}

/** What the list of all projects shows about a project, besides the project itself. */
export interface ProjectListFacts {
  project_id: number;
  /** The tests by their newest result. */
  latest: { passed: number; failed: number; blocked: number };
  last_activity: string;
  has_api: boolean;
  github_action: boolean;
  creator: string;
  is_shared: boolean;
  may_delete: boolean;
}

export function listProjectFacts(): Promise<ProjectListFacts[]> {
  return apiRequest<ProjectListFacts[]>('/api/v1/projects/list-facts');
}

export function getProject(projectId: number): Promise<Project> {
  return apiRequest<Project>(`/api/v1/projects/${projectId}`);
}

export function createProject(payload: ProjectCreatePayload): Promise<Project> {
  return apiRequest<Project>('/api/v1/projects', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function updateProject(projectId: number, payload: ProjectUpdatePayload): Promise<Project> {
  return apiRequest<Project>(`/api/v1/projects/${projectId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
}

export function deleteProject(projectId: number): Promise<void> {
  return apiRequest<void>(`/api/v1/projects/${projectId}`, {
    method: 'DELETE',
  });
}
