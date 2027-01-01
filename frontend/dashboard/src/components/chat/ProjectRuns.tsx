import { useCallback, useEffect, useState } from 'react';
import { ChevronDown, ChevronLeft, RefreshCw, RotateCcw, Square } from 'lucide-react';
import { cancelRun, getRunResults, listBackendRuns, listFrontendRuns, type TestRunRecord } from '../../api/executions';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { formatDateTime, shortAgo, shortDateTime } from '../dateTime';
import { statusLabel } from '../testing/grouping';
import { Badge, Button, LoadingState, Notice, useToast } from '../ui';
import { ReelDrawing } from './LineDrawings';
import { EmptyList, FilterButton, SearchField, Separator, SortHeader } from './ListTools';
import { Popover } from './Popover';
import { StateBadge } from './ResultParts';
import { RunPanel } from './RunPanel';
import type { TestViewProps } from './TestView';
import { useTestRun } from './useTestRun';

const RUN_STATE: Record<TestRunRecord['status'], string> = {
  queued: 'Waiting', running: 'Running', completed: 'Finished', failed: 'Stopped with an error', cancelled: 'Cancelled',
};
const runName = (run: TestRunRecord) => `${run.module_type === 'backend' ? 'API' : 'Website'} run #${run.id}`;
const isGoing = (run: TestRunRecord) => run.status === 'queued' || run.status === 'running';

/** Whether everything passed; '' while that is not known. */
function outcome(run: TestRunRecord): '' | 'passed' | 'problems' | 'stopped' {
  if (isGoing(run)) return '';
  if (run.failed_tests + run.error_tests > 0) return 'problems';
  return run.status === 'completed' ? 'passed' : 'stopped';
}

const GONE = { id: 0, approval_status: 'rejected' } as TestCaseRecord; // counted among those left out

function RunResult({ run }: { run: TestRunRecord }) {
  if (isGoing(run)) return <StateBadge state="running" text={`${run.passed_tests + run.failed_tests + run.error_tests} of ${run.total_tests} done`} />;
  const parts = ([['passed', run.passed_tests], ['failed', run.failed_tests], ['blocked', run.error_tests]] as const).filter(([, n]) => n > 0);
  return (
    <>
      <span className="flex gap-1">
        {parts.map(([state, n]) => (
          <span key={state} role="img" aria-label={`${n} ${state}`}>
            <StateBadge state={state} text={String(n)} />
          </span>
        ))}
        {run.status !== 'completed' && <Badge tone="amber">{RUN_STATE[run.status]}</Badge>}
      </span>
      <span className="mt-1 block text-xs text-slate-500">
        {run.passed_tests} of {run.total_tests} passed
      </span>
    </>
  );
}

function ReRun({ run, disabled, onAll, onWrong }: { run: TestRunRecord; disabled: boolean; onAll: () => void; onWrong: () => void }) {
  const wrong = run.failed_tests + run.error_tests;
  const row = 'flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm font-medium text-slate-900 hover:bg-slate-100 disabled:text-slate-400 disabled:hover:bg-transparent';
  return (
    <Popover
      width={196}
      trigger={(props) => (
        <Button size="sm" variant="secondary" disabled={disabled} icon={<RefreshCw className="h-3.5 w-3.5" />} {...props}>
          Re-Run
          <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
        </Button>
      )}
    >
      {(close) => (
        <>
          <button type="button" className={row} disabled={wrong === 0} title={wrong === 0 ? 'Every test passed' : 'Those that failed or were blocked'} onClick={() => { close(); onWrong(); }}>
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Re-Run Failed
          </button>
          <button type="button" className={row} onClick={() => { close(); onAll(); }}>
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Re-Run All
          </button>
        </>
      )}
    </Popover>
  );
}

export interface ProjectRunsProps extends Pick<TestViewProps, 'onAsk' | 'onTest' | 'onSettings'> {
  project: Project;
  overview: ProjectOverview | null;
  tests: TestCaseRecord[];
  busy: boolean;
  /** The run that is open. */
  openId: number | null;
  onOpen: (runId: number | null) => void;
  onOpenTest: (runId: number, testCaseId: number) => void;
  onRun: (ids: number[], confirmDestructive: boolean) => void;
}

/** The past runs. Opening one shows its results and lets it run again. */
export function ProjectRuns({ project, overview, tests, busy, openId, onOpen, onOpenTest, onRun, onAsk, onTest, onSettings }: ProjectRunsProps) {
  const projectId = project.id;
  const [runs, setRuns] = useState<TestRunRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [kind, setKind] = useState('');
  const [result, setResult] = useState('');
  const [days, setDays] = useState('');
  const [stopping, setStopping] = useState<number | null>(null);
  const [newestFirst, setNewestFirst] = useState(true);

  const load = useCallback(async () => {
    try {
      const lists = await Promise.all([listFrontendRuns(projectId), listBackendRuns(projectId)]);
      setRuns(lists.flat().sort((a, b) => b.id - a.id));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The runs could not be loaded.');
    }
  }, [projectId]);
  useEffect(() => {
    void load();
  }, [load]);
  const going = Boolean(runs?.some(isGoing));
  useEffect(() => {
    if (!going) return;
    const timer = window.setInterval(() => void load(), 4000);
    return () => window.clearInterval(timer);
  }, [going, load]);

  const open = runs?.find((r) => r.id === openId) ?? null;
  const { run, dialogs } = useTestRun(project, overview, onRun);
  const { showToast } = useToast();

  // Running again never changes data on a live site.
  const again = async (of: TestRunRecord, onlyWrong: boolean) => {
    try {
      const results = await getRunResults(of.id);
      const ids = new Set(results.filter((r) => !onlyWrong || r.status === 'failed' || r.status === 'error').map((r) => r.test_case_id));
      run([...ids].map((id) => tests.find((t) => t.id === id) ?? GONE));
    } catch (err) {
      showToast({ title: 'The run could not be started', message: err instanceof Error ? err.message : undefined, variant: 'error' });
    }
  };
  const stop = async (of: TestRunRecord) => {
    setStopping(of.id);
    try {
      await cancelRun(of.id);
      await load();
    } catch (err) {
      showToast({ title: 'The run could not be stopped', message: err instanceof Error ? err.message : undefined, variant: 'error' });
    } finally {
      setStopping(null);
    }
  };
  /** What can be done with a run: stop it while it goes on, start it again afterwards. */
  const actions = (of: TestRunRecord) =>
    isGoing(of) ? (
      <Button size="sm" variant="secondary" loading={stopping === of.id} icon={<Square className="h-3 w-3" />} onClick={() => void stop(of)}>
        Stop
      </Button>
    ) : (
      <ReRun run={of} disabled={busy} onAll={() => void again(of, false)} onWrong={() => void again(of, true)} />
    );

  if (error && !runs) return <Notice tone="error">{error}</Notice>;
  if (!runs) return <LoadingState title="Loading the runs" />;

  if (open) {
    return (
      <div className="space-y-4">
        {dialogs}
        <div className="flex flex-wrap items-center gap-3">
          <Button size="sm" variant="secondary" icon={<ChevronLeft className="h-3.5 w-3.5" />} onClick={() => onOpen(null)}>
            All Runs
          </Button>
          <div className="min-w-0 flex-1">
            <h3 className="text-[15px] font-medium text-slate-900">{runName(open)}</h3>
            <p className="text-xs text-slate-500">
              {RUN_STATE[open.status]} · {formatDateTime(open.started_at ?? open.created_at)}
            </p>
          </div>
          {actions(open)}
        </div>
        <RunPanel key={`${open.id}-${open.status}`} session={null} project={project} overview={overview} tests={tests} busy={busy} onRun={onRun} onAsk={onAsk} onTest={onTest} onSettings={onSettings} lastRunIds={[open.id]} onOpenTest={onOpenTest} />
      </div>
    );
  }

  const words = search.trim().toLowerCase();
  const since = days ? Date.now() - Number(days) * 86_400_000 : 0;
  const shown = runs
    .filter((r) => `${runName(r)} ${shortDateTime(r.started_at ?? r.created_at)}`.toLowerCase().includes(words) && (!kind || r.module_type === kind) && (!result || outcome(r) === result) && new Date(r.created_at).getTime() >= since)
    .sort((a, b) => (newestFirst ? b.id - a.id : a.id - b.id));
  return (
    <div className="space-y-3">
      {dialogs}
      {error && <Notice tone="error">{error}</Notice>}
      {openId !== null && <Notice tone="warning">Run #{openId} is not in this project any more.</Notice>}
      <div className="flex items-center gap-2">
        <SearchField label="Search Runs" value={search} onChange={setSearch} />
        <Separator />
        <FilterButton
          filters={[
            { label: 'Kind', value: kind, onChange: setKind, options: [{ value: '', label: 'All' }, { value: 'frontend', label: 'Website' }, { value: 'backend', label: 'API' }] },
            { label: 'When', value: days, onChange: setDays, options: [{ value: '', label: 'Any time' }, { value: '1', label: 'Last 24 hours' }, { value: '7', label: 'Last 7 days' }, { value: '30', label: 'Last 30 days' }] },
            {
              label: 'Result', value: result, onChange: setResult,
              options: [
                { value: '', label: 'All' },
                { value: 'passed', label: 'Everything passed' },
                { value: 'problems', label: 'Something failed or was blocked' },
                { value: 'stopped', label: 'Stopped early' },
              ],
            },
          ]}
        />
      </div>
      <div className="relative overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-slate-200 text-xs text-slate-500">
            <tr>
              <th scope="col" className="w-1/3 py-2.5 pl-3 font-normal" aria-sort={newestFirst ? 'descending' : 'ascending'}>
                <SortHeader up={!newestFirst} onToggle={() => setNewestFirst(!newestFirst)}>
                  Run
                </SortHeader>
              </th>
              <th scope="col" className="px-2 font-normal">Environment</th>
              <th scope="col" className="px-2 font-normal">Result</th>
              <th scope="col"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {shown.map((r) => (
              // The whole row opens the run; the button in it is for the keyboard.
              <tr key={r.id} className="cursor-pointer hover:bg-slate-50" onClick={() => onOpen(r.id)}>
                <td className="whitespace-nowrap py-3.5 pl-3 pr-2">
                  <span className="flex items-center gap-2">
                    <button type="button" aria-label={`${runName(r)}, ${shortDateTime(r.started_at ?? r.created_at)}`} className="text-left">
                      <span className="block font-medium text-slate-900">{shortDateTime(r.started_at ?? r.created_at)}</span>
                      <span className="block text-xs text-slate-500" title={formatDateTime(r.created_at)}>
                        {shortAgo(r.started_at ?? r.created_at)} · {runName(r)}
                      </span>
                    </button>
                    {r.id === runs[0].id && <Badge tone="neutral">Latest</Badge>}
                  </span>
                </td>
                <td className="px-2">
                  <span title={(r.environment_name ?? 'default') === (project.environment_name ?? 'default') ? statusLabel(project.environment_type) : undefined}>
                    <Badge tone="neutral">{r.environment_name ?? 'default'}</Badge>
                  </span>
                </td>
                <td className="whitespace-nowrap px-2">
                  <RunResult run={r} />
                </td>
                <td className="py-2 pl-2 pr-3" onClick={(e) => e.stopPropagation()}>
                  <span className="flex justify-end">{actions(r)}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {runs.length === 0 ? (
        <EmptyList
          drawing={<ReelDrawing />}
          title="No runs yet"
          text="Run your test cases to see results here. Every run captures pass/fail status, failing steps, and pictures you can review."
        />
      ) : (
        shown.length === 0 && <p className="py-10 text-center text-sm text-slate-500">No run matches your search and filters.</p>
      )}
    </div>
  );
}
