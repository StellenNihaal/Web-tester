import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Check, Clock, Loader2, Minus, X } from 'lucide-react';
import type { ChatSession } from '../../api/chatApi';
import { getRunById, getRunResults, type TestResultRecord, type TestRunRecord } from '../../api/executions';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { shortDateTime } from '../dateTime';
import { describeStep } from '../testing/describeTest';
import { groupByCategory, plainTitle, useCaseOf as categoryOf } from '../testing/grouping';
import { runningRuns } from '../testing/runningRuns';
import { Button, ChoiceTabs, LoadingState, Notice } from '../ui';
import { useLiveStep } from './liveFeed';
import { pagesOf, pathOf } from './pageFlow';
import { PageMap } from './PageMap';
import { placeAddress } from './places';
import { TestView, type TestViewProps } from './TestView';
import { useElapsed } from './useElapsed';
import { useRunJobs } from './useRunJobs';

interface RunRow {
  key: string;
  testCaseId: number;
  runId: number;
  title: string;
  state: string;
  result: TestResultRecord | null;
}

const MARK: Record<string, { label: string; color: string; icon: typeof Check }> = {
  passed: { label: 'Passed', color: 'text-emerald-700', icon: Check },
  failed: { label: 'Failed', color: 'text-red-700', icon: X },
  error: { label: 'Blocked', color: 'text-amber-700', icon: Minus },
  running: { label: 'Running', color: 'text-sky-700', icon: Loader2 },
  waiting: { label: 'Waiting', color: 'text-slate-500', icon: Clock },
  skipped: { label: 'Skipped', color: 'text-slate-500', icon: Minus },
};
// What needs attention comes first.
const ORDER = ['failed', 'error', 'running', 'waiting', 'skipped', 'passed'];
const BAR: Record<string, string> = { passed: 'bg-emerald-500', failed: 'bg-red-500', error: 'bg-amber-400', running: 'bg-sky-400', skipped: 'bg-slate-300' };
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;
const isGoing = (status: string) => status === 'queued' || status === 'running';

function lastPicture(result: TestResultRecord | null): number | undefined {
  const shots = result?.artifacts?.filter((a) => a.artifact_type === 'screenshot') ?? [];
  return shots[shots.length - 1]?.id;
}

function TestLine({ row, pages, onOpen, onTrace }: { row: RunRow; pages: string[]; onOpen: () => void; onTrace: (on: boolean) => void }) {
  const { label, color, icon: Icon } = MARK[row.state] ?? MARK.waiting;
  const picture = lastPicture(row.result);
  const why = row.state === 'failed' || row.state === 'error' ? (row.result?.explanation ?? row.result?.error_description) : null;
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        onMouseEnter={() => onTrace(true)}
        onMouseLeave={() => onTrace(false)}
        onFocus={() => onTrace(true)}
        onBlur={() => onTrace(false)}
        className="flex w-full items-start gap-3 rounded-lg px-2 py-2 text-left hover:bg-slate-100"
      >
        <span className="flex h-9 w-14 shrink-0 items-center justify-center overflow-hidden rounded border border-slate-200 bg-slate-50">
          {picture ? <img src={`/api/api/v1/evidence/${picture}`} alt="" loading="lazy" className="h-full w-full object-cover object-top" /> : <Icon className={`h-4 w-4 ${color} ${row.state === 'running' ? 'animate-spin' : ''}`} aria-hidden="true" />}
        </span>
        <span className="min-w-0 flex-1">
          <span className="line-clamp-2 block text-sm text-slate-900">{row.title}</span>
          <span className="flex items-center gap-1 text-xs text-slate-500">
            <Icon className={`h-3 w-3 shrink-0 ${color}`} aria-hidden="true" />
            <span className={color}>{label}</span>
            {pages.length > 0 && <span className="truncate">· {plural(new Set(pages).size, 'page')}</span>}
          </span>
          {why && <span className="mt-0.5 line-clamp-2 block text-xs text-red-700">{why}</span>}
        </span>
      </button>
    </li>
  );
}

export interface RunPanelProps extends Pick<TestViewProps, 'busy' | 'onRun' | 'onAsk' | 'onTest' | 'onSettings'> {
  session: ChatSession | null;
  project: Project | null;
  overview: ProjectOverview | null;
  tests: TestCaseRecord[];
  /** Outside a conversation: the newest runs of the project. */
  lastRunIds?: number[];
  onOpenTest: (runId: number, testCaseId: number) => void;
  onShowTests?: () => void;
}

/** One run: how far it is, the pages it goes through, and every test. */
export function RunPanel({ session, project, overview, tests, lastRunIds = [], onOpenTest, onShowTests, ...forTest }: RunPanelProps) {
  const { pathname } = useLocation();
  const [runs, setRuns] = useState<TestRunRecord[]>([]);
  const [results, setResults] = useState<TestResultRecord[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [view, setView] = useState<'tests' | 'map' | null>(null);
  const [traced, setTraced] = useState<string | null>(null);
  const runKey = (session?.run_ids ?? lastRunIds).join(',');
  const runIds = runKey.split(',');
  const jobs = useRunJobs(session, project?.id).filter((j) => runIds.includes(String(j.result_reference?.run_id)));
  const running = jobs.some((j) => j.job_type.endsWith('_execution') && isGoing(j.status)) || (!session && runs.some((r) => isGoing(r.status)));

  const load = useCallback(async () => {
    const ids = runKey ? runKey.split(',').map(Number) : [];
    try {
      const [r, all] = await Promise.all([Promise.all(ids.map(getRunById)), Promise.all(ids.map(getRunResults))]);
      setRuns(r);
      setResults(all.flat());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The run could not be loaded.');
    } finally {
      setLoaded(true);
    }
  }, [runKey]);

  useEffect(() => {
    void load();
    if (!running) return;
    const timer = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(timer);
  }, [load, running]);

  const filmed = jobs.find((j) => j.job_type === 'frontend_execution' && j.status === 'running');
  const now = useLiveStep(filmed?.id);
  // It stays with the live test. A test that was clicked stays open until it runs, or Back to Live is clicked.
  const nowKey = filmed && now ? `t${now.test_case_id}` : null;
  useEffect(() => {
    if (nowKey) setChosen((c) => (c === nowKey ? null : c));
  }, [nowKey]);
  // The result of the test before is there as soon as the next one is announced.
  useEffect(() => {
    if (nowKey) void load();
  }, [nowKey, load]);
  const strip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    strip.current?.querySelector('[aria-pressed="true"]')?.scrollIntoView?.({ block: 'nearest', inline: 'center', behavior: 'smooth' });
  }, [nowKey, chosen]);
  const goLive = useCallback(() => setChosen(null), []);
  const began = runs.map((r) => r.started_at).filter((t) => t !== null).sort()[0];
  const ended = runs.map((r) => r.finished_at).filter((t) => t !== null).sort().at(-1);
  const time = useElapsed(began, running, ended);

  if (!runKey) return <p className="py-16 text-center text-sm text-slate-500">No test has run in this conversation yet.</p>;
  if (!loaded) return <LoadingState title="Loading the run" />;

  const byId = new Map(tests.map((t) => [t.id, t]));
  const name = (id: number, title?: string | null) => plainTitle(title ?? byId.get(id)?.title ?? `Test #${id}`);
  const rows: RunRow[] = [
    ...results.map((r) => ({ key: `t${r.test_case_id}`, testCaseId: r.test_case_id, runId: r.test_run_id, title: name(r.test_case_id, r.test_title), state: r.status as string, result: r as TestResultRecord | null })),
    ...runningRuns(jobs, runs.map((r) => r.id), results).flatMap((run) =>
      run.tests.filter((t) => t.state !== 'done').map((t) => ({ key: `t${t.testCaseId}`, testCaseId: t.testCaseId, runId: run.runId, title: name(t.testCaseId), state: t.state as string, result: null })),
    ),
  ];
  // In the order in which they run, so nothing jumps; afterwards what needs attention comes first.
  const order = jobs.flatMap((j) => j.test_case_ids ?? []);
  const current = filmed && now ? rows.find((r) => r.testCaseId === now.test_case_id && !r.result) : undefined;
  for (const row of rows) if (current && !row.result) row.state = order.indexOf(row.testCaseId) > order.indexOf(current.testCaseId) ? 'waiting' : 'running';
  rows.sort((a, b) => (running ? order.indexOf(a.testCaseId) - order.indexOf(b.testCaseId) : ORDER.indexOf(a.state) - ORDER.indexOf(b.state)));
  // Outside a conversation the tests that still wait are not listed, but counted.
  const total = session ? rows.length : Math.max(rows.length, ...runs.map((r) => (isGoing(r.status) ? r.total_tests : 0)));
  const count = (state: string) => rows.filter((r) => r.state === state).length;
  const done = results.length;
  const passed = count('passed');
  const words = (['failed', 'error', 'running', 'waiting'] as const).filter((s) => count(s) > 0).map((s) => `${count(s)} ${MARK[s].label.toLowerCase()}`);

  const paths = rows
    .map((r) => ({ key: r.key, title: r.title, pages: byId.get(r.testCaseId)?.module_type === 'backend' ? [] : pagesOf(byId.get(r.testCaseId), r.result) }))
    .filter((p) => p.pages.length > 0);
  const at = now && pathOf(now.url);
  const live = filmed && now && at ? { jobId: filmed.id, path: at, title: plainTitle(now.title) } : null;
  const nowSteps = byId.get(now?.test_case_id ?? 0)?.structured_definition?.steps ?? [];
  const nowRow = rows.find((r) => r.testCaseId === now?.test_case_id);
  const groups = groupByCategory(rows, (r) => {
    const test = byId.get(r.testCaseId);
    return test ? categoryOf(test) : 'Deleted tests';
  });

  const hasMap = paths.length > 0 || Boolean(live);
  // The browser of the test that runs, one test after the other. The way through the pages is one click away.
  const shown = view ?? 'tests';
  const following = running && !rows.some((r) => r.key === chosen);
  const open = rows.find((r) => r.key === chosen) ?? nowRow ?? (running ? rows.find((r) => r.state === 'running') : undefined) ?? rows[0];
  const place = `Test ${rows.indexOf(open) + 1} of ${total}`;
  const openTest = (row: RunRow) => {
    if (row !== nowRow) onOpenTest(row.runId, row.testCaseId);
    else {
      setChosen(null);
      setView('tests');
    }
  };

  return (
    <div className="@container space-y-4">
      {error && <Notice tone="error">{error}</Notice>}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="wt-serif text-2xl text-slate-900">Run: {runs[0] ? shortDateTime(began ?? runs[0].created_at) : ''}</h3>
          <p className="mt-0.5 break-all text-xs text-slate-500">
            {plural(total, 'test')}
            {project && ` on ${project.base_url} · ${runs[0]?.environment_name ?? 'default'}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {runs.map((r) => (
            <Link key={r.id} className="px-1 text-xs font-medium text-blue-700 hover:underline" to={placeAddress(r.project_id, 'report', { run: r.id }, pathname)}>
              {runs.length > 1 ? (r.module_type === 'backend' ? 'API report' : 'Website report') : 'Full report'}
            </Link>
          ))}
          {hasMap && project && (
            <ChoiceTabs<'tests' | 'map'>
              label="View of the run"
              value={shown}
              onChange={setView}
              options={[
                { value: 'tests', label: 'Tests' },
                { value: 'map', label: 'Page map' },
              ]}
            />
          )}
          {onShowTests && (
            <Button size="sm" variant="secondary" onClick={onShowTests}>
              View Test Cases
            </Button>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
        <p role="status" className="shrink-0">
          <span className="font-medium text-slate-900">{running ? 'Running' : `${passed} of ${total} passed`}</span>
          {words.length > 0 && <span className="text-slate-500"> · {words.join(' · ')}</span>}
        </p>
        <span role="progressbar" aria-label="Tests done" aria-valuemin={0} aria-valuemax={total} aria-valuenow={done} className="flex h-1.5 min-w-24 flex-1 gap-0.5 overflow-hidden rounded-full bg-slate-100">
          {['passed', 'failed', 'error', 'skipped', 'running'].filter((s) => count(s) > 0).map((s) => (
            <span key={s} className={`${BAR[s]} ${s === 'running' ? 'motion-safe:animate-pulse' : ''}`} style={{ width: `${(count(s) / Math.max(1, total)) * 100}%` }} />
          ))}
        </span>
        <p className="shrink-0 tabular-nums text-slate-500">
          {done}/{total}
          {time && ` · ${time}`}
        </p>
      </div>

      {shown === 'tests' && project && open && (
        <>
          {rows.length > 1 && (
            <div ref={strip} role="group" aria-label="Tests of this run" className="flex gap-1.5 overflow-x-auto pb-1">
              {rows.map((row) => {
                const { label, color, icon: Icon } = MARK[row.state] ?? MARK.waiting;
                return (
                  <button
                    key={row.key}
                    type="button"
                    aria-pressed={row === open}
                    title={`${label}: ${row.title}`}
                    onClick={() => setChosen(row === nowRow ? null : row.key)}
                    className={`flex max-w-64 shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs ${row === open ? 'border-slate-400 bg-white font-medium text-slate-900' : 'border-slate-200 text-slate-600 hover:bg-slate-100'}`}
                  >
                    <Icon className={`h-3.5 w-3.5 shrink-0 ${color} ${row.state === 'running' ? 'animate-spin' : ''}`} role="img" aria-label={label} />
                    <span className="truncate">{row.title}</span>
                  </button>
                );
              })}
            </div>
          )}
          <TestView project={project} overview={overview} session={session} tests={tests} runId={open.runId} testCaseId={open.testCaseId} following={following ? place : undefined} onLive={goLive} {...forTest} />
        </>
      )}

      {shown === 'map' && (
      <div className={`grid gap-4 ${paths.length > 0 || live ? '@3xl:grid-cols-[minmax(0,1fr)_18rem]' : ''}`}>
        {(paths.length > 0 || live) && (
          <div className="min-w-0 space-y-2">
            <PageMap paths={paths} results={results} traced={traced} live={live} />
            {filmed && (
              <div role="region" aria-label="Running now" className="wt-card flex items-center gap-3 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-sm">
                <Loader2 className="h-4 w-4 shrink-0 animate-spin text-slate-500" aria-hidden="true" />
                <p className="min-w-0 flex-1">
                  <span className="block truncate font-medium text-slate-900">{now ? plainTitle(now.title) : 'Opening the browser and signing in'}</span>
                  {now && (
                    <span className="block truncate text-xs text-slate-500">
                      {now.step > 0 ? `Step ${now.step} of ${now.steps}: ${nowSteps[now.step - 1] ? describeStep(nowSteps[now.step - 1]) : now.label}` : now.label}
                    </span>
                  )}
                </p>
                {nowRow && (
                  <Button size="sm" variant="secondary" onClick={() => openTest(nowRow)}>
                    Watch Live
                  </Button>
                )}
              </div>
            )}
          </div>
        )}
        <section aria-label="Tests" className="wt-card min-w-0 rounded-xl border border-slate-200 bg-white p-3">
          <h4 className="px-2 pb-1 text-sm font-medium text-slate-900">Tests</h4>
          <div className={paths.length > 0 ? '@3xl:max-h-[24rem] @3xl:overflow-y-auto' : ''}>
            {groups.map((g) => (
              <section key={g.category} aria-label={g.category} className="pt-1.5">
                <h5 className="px-2 text-xs text-slate-500">
                  {g.category} · {plural(g.items.length, 'test')}
                </h5>
                <ul>
                  {g.items.map((row) => (
                    <TestLine
                      key={row.key}
                      row={row}
                      pages={paths.find((p) => p.key === row.key)?.pages ?? []}
                      onOpen={() => openTest(row)}
                      onTrace={(on) => setTraced(on ? row.key : null)}
                    />
                  ))}
                </ul>
              </section>
            ))}
          </div>
          {paths.length > 0 && <p className="border-t border-slate-100 px-2 pt-2 text-xs text-slate-500">Point at a test to see its way. Click to open it.</p>}
        </section>
      </div>
      )}
    </div>
  );
}
