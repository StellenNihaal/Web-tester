import { describe, expect, it } from 'vitest';
import type { BackgroundJob } from '../../api/jobsApi';
import { testsInRuns } from './grouping';

describe('testsInRuns', () => {
  const job = (id: number, status: string, ids: number[], extra: Partial<BackgroundJob> = {}) =>
    ({ id, project_id: 1, job_type: 'frontend_execution', status, test_case_ids: ids, ...extra }) as BackgroundJob;

  it('lists the tests of running and waiting runs of this project only', () => {
    const held = testsInRuns(
      [
        job(1, 'queued', [3, 4]),
        job(2, 'running', [4, 5]),
        job(3, 'completed', [6]),
        job(4, 'running', [7], { project_id: 2 }),
        job(5, 'running', [8], { job_type: 'frontend_test_generation' }),
      ],
      1,
    );
    expect([...held.entries()].sort()).toEqual([
      [3, 'waiting'],
      [4, 'running'],
      [5, 'running'],
    ]);
  });
});
