import type { TestResultRecord } from '../../api/executions';
import type { BackgroundJob } from '../../api/jobsApi';

export interface RunningTest {
  testCaseId: number;
  state: 'running' | 'waiting' | 'done';
}

export interface RunningRun {
  jobId: number;
  runId: number;
  tests: RunningTest[];
  done: number;
  percent: number;
}

/**
 * The runs of this page that are going on now, test by test. A run works through its tests in the order of the
 * job; a test is done once the run has its result, and the first one not done is the one running.
 */
export function runningRuns(jobs: BackgroundJob[], runIds: number[], results: TestResultRecord[]): RunningRun[] {
  return jobs
    .filter((job) => job.job_type.endsWith('_execution') && (job.status === 'running' || job.status === 'queued'))
    .flatMap((job) => {
      const runId = Number(job.result_reference?.run_id);
      const ids = job.test_case_ids ?? [];
      if (!runIds.includes(runId) || ids.length === 0) return [];
      const finished = new Set(results.filter((r) => r.test_run_id === runId).map((r) => r.test_case_id));
      let current = job.status === 'running';
      const tests = ids.map((id): RunningTest => {
        if (finished.has(id)) return { testCaseId: id, state: 'done' };
        if (current) {
          current = false;
          return { testCaseId: id, state: 'running' };
        }
        return { testCaseId: id, state: 'waiting' };
      });
      const done = tests.filter((t) => t.state === 'done').length;
      return [{ jobId: job.id, runId, tests, done, percent: Math.round((done / ids.length) * 100) }];
    });
}
