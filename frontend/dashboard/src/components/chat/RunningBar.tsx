import { Loader2 } from 'lucide-react';
import type { BackgroundJob } from '../../api/jobsApi';
import { useElapsed } from './useElapsed';

/** Above the message field while tests run: how far they are, and the way to watch them. */
export function RunningBar({ job, onWatch }: { job: BackgroundJob; onWatch: () => void }) {
  const time = useElapsed(job.started_at, job.status === 'running');
  const total = job.test_case_ids?.length ?? 0;
  // The worker says it as "3 of 10 test(s) finished · now: …".
  const done = Number(/^(\d+) of \d+ test/.exec(job.current_step ?? '')?.[1] ?? 0);
  return (
    <div className="wt-card mb-3 flex items-center gap-2.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-sm">
      <Loader2 className="h-4 w-4 shrink-0 animate-spin text-slate-500" aria-hidden="true" />
      <p className="min-w-0 flex-1 truncate text-slate-600">
        <span className="font-medium text-slate-900">{job.status === 'queued' ? 'The tests start soon' : 'Running the tests'}</span>
        {' · '}
        {done} of {total} done
        {time && <span className="tabular-nums"> · {time}</span>}
      </p>
      <button type="button" onClick={onWatch} className="shrink-0 rounded-lg px-2 py-1 text-xs font-medium text-slate-900 hover:bg-slate-100">
        Watch
      </button>
    </div>
  );
}
