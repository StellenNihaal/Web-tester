import { apiRequest } from './client';

/** A browser on the server in which a person logs in to the tested website. */
export interface LiveLoginState {
  id: string;
  state: 'opening' | 'open' | 'checking' | 'saved' | 'failed' | 'closed';
  message: string;
  url: string;
  /** It looks as if the login is finished. */
  signed_in: boolean;
  version: number;
  width: number;
  height: number;
  /** JPEG as base64, when it is newer than the one asked with. */
  picture: string | null;
}

export type LiveEvent =
  | { type: 'move' | 'down' | 'up'; x: number; y: number }
  | { type: 'wheel'; x: number; y: number; y_by: number }
  | { type: 'text'; text: string }
  | { type: 'key'; key: string }
  | { type: 'back' | 'reload' };

const base = (projectId: number) => `/api/v1/projects/${projectId}/live-login`;

export function openLiveLogin(projectId: number, profileId: number | null): Promise<LiveLoginState> {
  return apiRequest<LiveLoginState>(base(projectId), { method: 'POST', body: JSON.stringify({ profile_id: profileId }) });
}

/** Answers as soon as something is newer than `after`, or after a few seconds. */
export function lookAtLiveLogin(projectId: number, id: string, after: number): Promise<LiveLoginState> {
  return apiRequest<LiveLoginState>(`${base(projectId)}/${id}?after=${after}`);
}

export function sendLiveEvents(projectId: number, id: string, events: LiveEvent[]): Promise<void> {
  return apiRequest<void>(`${base(projectId)}/${id}/events`, { method: 'POST', body: JSON.stringify({ events }) });
}

export function saveLiveLogin(projectId: number, id: string): Promise<void> {
  return apiRequest<void>(`${base(projectId)}/${id}/save`, { method: 'POST' });
}

export function closeLiveLogin(projectId: number, id: string): Promise<void> {
  return apiRequest<void>(`${base(projectId)}/${id}`, { method: 'DELETE' });
}
