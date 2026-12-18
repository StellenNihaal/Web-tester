import { apiRequest } from './client';

export type BackendAuthType =
  | 'bearer'
  | 'basic'
  | 'api_key'
  | 'oauth2'
  | 'cookie'
  | 'custom_headers';

export interface AuthProfileRecord {
  id: number;
  project_id: number;
  name: string;
  module_type: 'frontend' | 'backend';
  auth_type: string;
  login_url: string | null;
  instructions: string | null;
  masked_credentials: Record<string, unknown>;
  has_storage_state: boolean;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AuthTestResultRecord {
  profile_id: number;
  module_type: string;
  auth_type: string;
  success: boolean;
  message: string;
  status_code: number | null;
  has_storage_state: boolean;
}

export function listProjectAuthProfiles(projectId: number): Promise<AuthProfileRecord[]> {
  return apiRequest<AuthProfileRecord[]>(`/api/v1/projects/${projectId}/auth-profiles`);
}

export function createFrontendAuth(
  projectId: number,
  payload: {
    name: string;
    login_url: string;
    instructions?: string;
    credentials: {
      username: string;
      password: string;
      username_selector: string;
      password_selector: string;
      submit_selector: string;
      success_url_pattern?: string;
    };
  },
): Promise<AuthProfileRecord> {
  return apiRequest<AuthProfileRecord>(
    `/api/v1/projects/${projectId}/auth-profiles/frontend`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export function createBackendAuth(
  projectId: number,
  payload: {
    name: string;
    instructions?: string;
    credentials: Record<string, unknown>;
  },
): Promise<AuthProfileRecord> {
  return apiRequest<AuthProfileRecord>(
    `/api/v1/projects/${projectId}/auth-profiles/backend`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export function testProjectAuthProfile(
  projectId: number,
  profileId: number,
): Promise<AuthTestResultRecord> {
  return apiRequest<AuthTestResultRecord>(
    `/api/v1/projects/${projectId}/auth-profiles/${profileId}/test`,
    {
      method: 'POST',
      body: JSON.stringify({}),
    },
  );
}

/** Opens a browser window on the computer that runs WebTester; answers when that window is closed. */
export function logInByHand(projectId: number, profileId: number): Promise<AuthTestResultRecord> {
  return apiRequest<AuthTestResultRecord>(
    `/api/v1/projects/${projectId}/auth-profiles/${profileId}/manual-login`,
    { method: 'POST' },
  );
}

export function deleteProjectAuthProfile(
  projectId: number,
  profileId: number,
): Promise<void> {
  return apiRequest<void>(`/api/v1/projects/${projectId}/auth-profiles/${profileId}`, {
    method: 'DELETE',
  });
}
