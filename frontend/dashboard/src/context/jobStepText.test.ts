import { describe, expect, it } from 'vitest';
import type { BackgroundJob } from '../api/jobsApi';
import { jobStepText } from './BackgroundJobsContext';

const job = (id: number, job_type: string, status: string, current_step = 'Queued') =>
  ({ id, job_type, status, current_step, progress_percent: 0, project_id: 1 }) as unknown as BackgroundJob;

describe('jobStepText', () => {
  it('says which job a waiting job waits for', () => {
    const run = job(6321, 'frontend_execution', 'running', '3 of 10 test(s) finished');
    const writing = job(6322, 'frontend_test_generation', 'queued');
    expect(jobStepText(writing, [writing, run])).toBe(
      'Waiting for the test run (job #6321) to finish. One job runs at a time; this one starts right after.',
    );
    expect(jobStepText(run, [writing, run])).toBe('3 of 10 test(s) finished');
    expect(jobStepText(writing, [writing])).toBe('Waiting to start');
  });
});
