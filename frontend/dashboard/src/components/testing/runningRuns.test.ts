import { describe, expect, it } from 'vitest';
import type { TestResultRecord } from '../../api/executions';
import type { BackgroundJob } from '../../api/jobsApi';
import { runningRuns } from './runningRuns';

const job = (status: string, ids: number[], runId = 40, extra: Partial<BackgroundJob> = {}) =>
  ({
    id: 9,
    project_id: 1,
    job_type: 'frontend_execution',
    status,
    progress_percent: 25,
    test_case_ids: ids,
    result_reference: { run_id: runId },
    ...extra,
  }) as BackgroundJob;
const result = (testCaseId: number, runId: number) =>
  ({ test_case_id: testCaseId, test_run_id: runId }) as TestResultRecord;

describe('runningRuns', () => {
  it('works out which test runs, which wait and how far the run is', () => {
    const [run] = runningRuns([job('running', [1, 2, 3, 4])], [40], [result(1, 40), result(2, 12), result(3, 40)]);
    expect(run.tests.map((t) => t.state)).toEqual(['done', 'running', 'done', 'waiting']);
    expect(run.done).toBe(2);
    expect(run.percent).toBe(50);
  });

  it('leaves out runs of other pages, finished jobs and jobs that run no tests', () => {
    expect(runningRuns([job('running', [1], 41)], [40], [])).toEqual([]);
    expect(runningRuns([job('completed', [1])], [40], [])).toEqual([]);
    expect(runningRuns([job('running', [1], 40, { job_type: 'frontend_test_generation' })], [40], [])).toEqual([]);
    const [queued] = runningRuns([job('queued', [1, 2])], [40], []);
    expect(queued.tests.map((t) => t.state)).toEqual(['waiting', 'waiting']);
  });
});
