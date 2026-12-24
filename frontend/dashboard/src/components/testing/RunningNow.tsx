import { Clock, Loader2 } from 'lucide-react';
import type { TestResultRecord } from '../../api/executions';
import type { BackgroundJob } from '../../api/jobsApi';
import { Badge, Card, CardHeader } from '../ui';
import { plainTitle } from './grouping';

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

/** What is running now in this batch: each test, and how far the run is. */
export function RunningNow({ runs, titles }: { runs: RunningRun[]; titles: Record<number, string | undefined> }) {
  if (runs.length === 0) return null;
  const name = (id: number) => (titles[id] ? plainTitle(titles[id] as string) : `Test #${id}`);
  return (
    <Card className="mb-5">
      <CardHeader
        title="Running now"
        description="Each test shows here while it runs. Its result appears below when it ends."
      />
      <div className="divide-y divide-slate-100">
        {runs.map((run) => (
          <section key={run.jobId} aria-label={`Run ${run.runId} progress`} className="px-5 py-4">
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span className="font-medium text-slate-800">
                {run.done} of {run.tests.length} test(s) finished
              </span>
              <span className="font-semibold tabular-nums text-blue-700">{run.percent}%</span>
            </div>
            <div
              role="progressbar"
              aria-valuenow={run.percent}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label={`Run ${run.runId} completion`}
              className="mt-2 h-2 w-full overflow-hidden rounded-full bg-slate-100"
            >
              <div className="h-full rounded-full bg-blue-600 transition-all" style={{ width: `${run.percent}%` }} />
            </div>
            <ul className="mt-3 space-y-1.5">
              {run.tests
                .filter((t) => t.state !== 'done')
                .map((t) => (
                  <li key={t.testCaseId} className="flex items-center justify-between gap-3 text-sm">
                    <span className={t.state === 'running' ? 'font-medium text-slate-900' : 'text-slate-500'}>
                      {name(t.testCaseId)}
                    </span>
                    {t.state === 'running' ? (
                      <Badge tone="blue">
                        <Loader2 className="mr-1 h-3 w-3 animate-spin" aria-hidden />
                        Running
                      </Badge>
                    ) : (
                      <Badge tone="neutral">
                        <Clock className="mr-1 h-3 w-3" aria-hidden />
                        Waiting
                      </Badge>
                    )}
                  </li>
                ))}
            </ul>
          </section>
        ))}
      </div>
    </Card>
  );
}
