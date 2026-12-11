export type BackendAuthType =
  | 'bearer'
  | 'basic'
  | 'api_key'
  | 'oauth2'
  | 'cookie'
  | 'custom_headers';

export interface AuthProfileItem {
  id: number;
  project_id: number;
  name: string;
  module_type: 'frontend' | 'backend';
  auth_type: string;
  login_url?: string | null;
  instructions?: string | null;
  masked_credentials: Record<string, unknown>;
  has_storage_state: boolean;
  is_active: boolean;
  created_at: string;
}

export interface AuthTestResult {
  profile_id: number;
  module_type: string;
  auth_type: string;
  success: boolean;
  message: string;
  status_code?: number | null;
  has_storage_state: boolean;
}

export async function fetchAuthProfiles(projectId: number): Promise<AuthProfileItem[]> {
  const res = await fetch(`/api/api/v1/projects/${projectId}/auth-profiles`);
  if (!res.ok) {
    throw new Error(`Failed to load auth profiles (${res.status})`);
  }
  return (await res.json()) as AuthProfileItem[];
}

export async function createFrontendAuthProfile(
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
): Promise<AuthProfileItem> {
  const res = await fetch(`/api/api/v1/projects/${projectId}/auth-profiles/frontend`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `Failed to create frontend auth (${res.status})`);
  }
  return data as AuthProfileItem;
}

export async function createBackendAuthProfile(
  projectId: number,
  payload: {
    name: string;
    instructions?: string;
    credentials: Record<string, unknown>;
  },
): Promise<AuthProfileItem> {
  const res = await fetch(`/api/api/v1/projects/${projectId}/auth-profiles/backend`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `Failed to create backend auth (${res.status})`);
  }
  return data as AuthProfileItem;
}

export async function testAuthProfile(
  projectId: number,
  profileId: number,
  testUrl?: string,
): Promise<AuthTestResult> {
  const res = await fetch(`/api/api/v1/projects/${projectId}/auth-profiles/${profileId}/test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(testUrl ? { test_url: testUrl } : {}),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `Auth test failed (${res.status})`);
  }
  return data as AuthTestResult;
}

export async function deleteAuthProfile(projectId: number, profileId: number): Promise<void> {
  const res = await fetch(`/api/api/v1/projects/${projectId}/auth-profiles/${profileId}`, {
    method: 'DELETE',
  });
  if (!res.ok) {
    throw new Error(`Failed to delete auth profile (${res.status})`);
  }
}
