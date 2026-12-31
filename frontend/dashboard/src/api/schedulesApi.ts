import { apiRequest } from './client';

export type ScheduleFrequency = 'hourly' | 'daily' | 'weekly' | 'monthly';

export interface ScheduleFields {
  name: string;
  frequency: ScheduleFrequency;
  hour: number;
  minute: number;
  /** 0 is Monday. */
  weekday: number;
  /** 1 to 28: every month has these days. */
  day: number;
  timezone: string;
  is_active: boolean;
}

export interface TestSchedule extends ScheduleFields {
  id: number;
  project_id: number;
  project_name: string | null;
  next_run_at: string;
  last_run_at: string | null;
  last_run_ids: number[];
  last_note: string | null;
}

export function listSchedules(): Promise<TestSchedule[]> {
  return apiRequest<TestSchedule[]>('/api/v1/schedules');
}

export function createSchedule(projectId: number, fields: ScheduleFields): Promise<TestSchedule> {
  return apiRequest<TestSchedule>(`/api/v1/projects/${projectId}/schedules`, {
    method: 'POST',
    body: JSON.stringify(fields),
  });
}

export function updateSchedule(id: number, fields: ScheduleFields): Promise<TestSchedule> {
  return apiRequest<TestSchedule>(`/api/v1/schedules/${id}`, { method: 'PUT', body: JSON.stringify(fields) });
}

export function deleteSchedule(id: number): Promise<void> {
  return apiRequest<void>(`/api/v1/schedules/${id}`, { method: 'DELETE' });
}

/** Runs the approved tests now. The planned times stay as they are. */
export function runScheduleNow(id: number): Promise<TestSchedule> {
  return apiRequest<TestSchedule>(`/api/v1/schedules/${id}/run`, { method: 'POST' });
}
