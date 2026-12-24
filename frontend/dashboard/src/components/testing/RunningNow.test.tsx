import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { TestResultRecord } from '../../api/executions';
import type { BackgroundJob } from '../../api/jobsApi';
import { RunningNow, runningRuns } from './RunningNow';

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

describe('Running now', () => {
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

  it('shows the running test, the waiting ones and the percentage', () => {
    const runs = runningRuns([job('running', [1, 2, 3])], [40], [result(1, 40)]);
    render(
      <RunningNow
        runs={runs}
        titles={{ 1: '[FE-1] Open login', 2: '[FE-2] Save settings', 3: '[FE-3] Delete staff' }}
      />,
    );
    const run = screen.getByRole('region', { name: 'Run 40 progress' });
    expect(within(run).getByText('1 of 3 test(s) finished')).toBeTruthy();
    expect(within(run).getByText('33%')).toBeTruthy();
    expect(within(run).getByRole('progressbar').getAttribute('aria-valuenow')).toBe('33');
    expect(within(run).getByText('Save settings').closest('li')?.textContent).toContain('Running');
    expect(within(run).getByText('Delete staff').closest('li')?.textContent).toContain('Waiting');
    expect(within(run).queryByText('Open login')).toBeNull();
  });

  it('shows nothing when nothing runs', () => {
    const { container } = render(<RunningNow runs={[]} titles={{}} />);
    expect(container.textContent).toBe('');
  });
});
