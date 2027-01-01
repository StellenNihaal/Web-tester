import { apiRequest } from './client';

export interface Account {
  id: number;
  email: string;
  full_name: string | null;
  role: string;
}

export function getAccount(): Promise<Account> {
  return apiRequest<Account>('/api/v1/auth/me');
}

export function changeName(fullName: string): Promise<Account> {
  return apiRequest<Account>('/api/v1/auth/me', { method: 'PATCH', body: JSON.stringify({ full_name: fullName }) });
}

/** Signs out every other device. This one stays signed in. */
export function changePassword(current: string, next: string): Promise<void> {
  return apiRequest<void>('/api/v1/auth/password', {
    method: 'POST',
    body: JSON.stringify({ current_password: current, new_password: next }),
  });
}
