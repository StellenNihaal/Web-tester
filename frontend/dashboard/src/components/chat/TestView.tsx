import { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, Copy, Lightbulb, Minus, MonitorPlay, Play, Search, SlidersHorizontal, X } from 'lucide-react';
import type { ChatSession } from '../../api/chatApi';
import { getRunById, getRunResults, type TestResultRecord } from '../../api/executions';
import { getTestHistory, type ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { copyText } from '../copyText';
import { shortDateTime } from '../dateTime';
import { describeRequest, describeStep } from '../testing/describeTest';
import { plainTitle } from '../testing/grouping';
import { Notice, useToast } from '../ui';
import { BugTicket } from './BugTicket';
import { LiveBadge } from './BrowserFrame';
import { LivePicture } from './LiveParts';
import { useLiveStep } from './liveFeed';
import { Popover } from './Popover';
import { StateBadge } from './ResultParts';
import { actionsOf, isExact, kindOf, momentsOf, rows, type Action, type Row, type StepState } from './testActions';
import { StateIcon, TestPlan } from './TestPlan';
import { TestPlayer } from './TestPlayer';
import { useRunJobs } from './useRunJobs';
import { useTestRun } from './useTestRun';

const evidence = (id: number) => `/api/api/v1/evidence/${id}`;

const Empty = ({ children }: { children: string }) => <p className="py-6 text-center text-sm text-slate-500">{children}</p>;

function RunLog({ actions, sentences, test, notes }: { actions: Action[]; sentences: string[]; test: TestCaseRecord | undefined; notes: string[] }) {
  if (actions.length === 0) return <Empty>No step has run yet.</Empty>;
  const steps = test?.structured_definition?.steps ?? [];
  return (
    <ol className="divide-y divide-slate-100">
      {actions.map((a) => (
        <li key={a.step} className="flex items-start gap-3 py-2 text-sm">
          <span className="mt-0.5 shrink-0"><StateIcon state={a.status} /></span>
          <span className="w-7 shrink-0 tabular-nums text-slate-500">#{a.step}</span>
          <span className="min-w-0 flex-1 break-words text-slate-900">
            {sentences[a.step - 1] ?? 'A step of an older version of this test'}
            {notes[a.step - 1] && <span className="block text-xs text-slate-500">{notes[a.step - 1]}</span>}
          </span>
          {a.ms !== null && <span className="shrink-0 text-xs tabular-nums text-slate-500">{(a.ms / 1000).toFixed(1)} s</span>}
          <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600">{kindOf(steps[a.step - 1]?.action).label}</span>
        </li>
      ))}
    </ol>
  );
}

function Network({ lines }: { lines: { method: string; url: string; status: number | null; kind: string }[] }) {
  if (lines.length === 0) return <Empty>No request was recorded.</Empty>;
  return (
    <table className="w-full table-fixed text-left text-xs">
      <thead className="text-slate-500">
        <tr>
          <th className="w-16 py-2 font-normal">Method</th>
          <th className="py-2 font-normal">Address</th>
          <th className="w-14 py-2 font-normal">Status</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-slate-100">
        {lines.map((l, i) => (
          <tr key={i}>
            <td className="py-1.5 text-slate-600">{l.method}</td>
            <td className="truncate py-1.5 font-mono text-slate-900" title={l.url}>{l.url}</td>
            <td className={`py-1.5 tabular-nums ${(l.status ?? 0) >= 400 ? 'font-medium text-red-700' : 'text-slate-600'}`}>{l.status ?? '—'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const OUTCOME = {
  passed: { title: 'Test passed', icon: Check, band: 'bg-emerald-50', sign: 'bg-emerald-500 text-white', text: 'text-slate-800' },
  failed: { title: 'Test failed', icon: X, band: 'bg-red-50', sign: 'bg-red-500 text-white', text: 'text-red-800' },
  error: { title: 'Test blocked', icon: Minus, band: 'bg-amber-100/70', sign: 'bg-amber-400 text-amber-950', text: 'text-amber-800' },
  skipped: { title: 'Test skipped', icon: Minus, band: 'bg-slate-100', sign: 'bg-slate-300 text-slate-900', text: 'text-slate-800' },
};

function Analysis({ result, running, count, environment }: { result: TestResultRecord | null; running: boolean; count: number; environment: string | null }) {
  if (!result) {
    return <p className="px-3 py-3 text-sm text-slate-600">{running ? `Running · ${count} action${count === 1 ? '' : 's'} so far. What it means is said here when the test has ended.` : 'This test waits for its turn.'}</p>;
  }
  const { title, icon: Icon, band, sign, text } = OUTCOME[result.status];
  const said = result.explanation ?? result.error_description ?? result.actual_result;
  return (
    <>
      <p className={`flex flex-wrap items-center gap-2.5 px-3 py-1.5 text-sm font-medium text-slate-900 ${band}`}>
        <span className={`flex h-5 w-5 items-center justify-center rounded ${sign}`}>
          <Icon className="h-3.5 w-3.5" aria-hidden="true" />
        </span>
        {title}
        <span className="ml-auto text-xs font-normal text-slate-600">
          Ran {shortDateTime(result.executed_at)}
          {environment && ` · ${environment}`}
        </span>
      </p>
      <div className="space-y-3 px-3 py-3 text-sm">
        <div>
          <h5 className={`mb-1.5 inline-block rounded-md px-2 py-0.5 text-xs font-medium ${sign}`}>What happened</h5>
          <p className={`whitespace-pre-line break-words ${text}`}>{said || 'All checks passed.'}</p>
        </div>
        {result.review && (
          <div>
            <h5 className="mb-1.5 inline-block rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-900">
              Was the goal reached? {{ yes: 'Yes', no: 'No', unsure: 'Not certain' }[result.review.goal_reached]}
            </h5>
            <p className="text-slate-700">{result.review.reason}</p>
            {result.review.evidence && <p className="mt-0.5 text-xs text-slate-500">The website said: “{result.review.evidence}”</p>}
            <p className="mt-1 text-xs text-slate-500">This is the opinion of the AI. The video shows what really happened.</p>
          </div>
        )}
      </div>
    </>
  );
}

const WRITTEN_BY = {
  ai: 'Written by the AI. This script is what runs.',
  ai_corrected: 'Written by the AI and corrected to fit the page. This script is what runs.',
  app: 'Made from the steps of the test plan. This script is what runs.',
  user: 'Changed by a person. This script is what runs.',
};

function Code({ test }: { test: TestCaseRecord | undefined }) {
  const { showToast } = useToast();
  if (!test) return <Empty>This test was deleted.</Empty>;
  const { script, script_by: by, request, assertions } = test.structured_definition ?? {};
  const isApi = test.module_type === 'backend';
  const code = isApi ? JSON.stringify({ request, assertions }, null, 2) : (script ?? '');
  if (!code) return <Empty>This older test has no script. It runs from its steps.</Empty>;
  const copy = () =>
    copyText(code).then(
      () => showToast({ title: 'Code copied', variant: 'success' }),
      () => showToast({ title: 'The browser does not allow copying', variant: 'error' }),
    );
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <p className="flex shrink-0 items-center gap-3 border-b border-slate-100 px-3 py-2 text-xs text-slate-500">
        <span className="min-w-0 flex-1">
          {isApi ? 'The request and what is checked.' : WRITTEN_BY[by ?? 'app']}
        </span>
        <button type="button" onClick={() => void copy()} className="flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1 font-medium text-slate-800 hover:bg-slate-100">
          <Copy className="h-3.5 w-3.5" aria-hidden="true" />
          Copy
        </button>
      </p>
      <pre aria-label="Code of the test" className="min-h-0 flex-1 overflow-auto p-3 font-mono text-xs leading-relaxed text-slate-800">{code}</pre>
    </div>
  );
}

const tab = (on: boolean) => `whitespace-nowrap rounded-lg px-2.5 py-1 text-sm ${on ? 'bg-slate-100 font-medium text-slate-900' : 'text-slate-600 hover:bg-slate-50'}`;

export interface TestViewProps {
  project: Project;
  overview: ProjectOverview | null;
  session: ChatSession | null;
  tests: TestCaseRecord[];
  runId: number;
  testCaseId: number;
  busy: boolean;
  onRun: (ids: number[], confirmDestructive: boolean) => void;
  /** Sends a question to the agent. */
  onAsk: (question: string) => void;
  /** The test was changed here. */
  onTest: (test: TestCaseRecord) => void;
  /** Opens the settings for runs. */
  onSettings: () => void;
  /** It follows the run: the next test takes its place when this one has ended. Such as "Test 2 of 5". */
  following?: string;
  /** Goes to the test that runs now. */
  onLive?: () => void;
}

type View = 'preview' | 'code' | 'history';
type Part = 'analysis' | 'log' | 'network' | 'console';

/** One test of a run: its plan on the left; on the right the browser, live while it runs, and what happened. */
export function TestView(props: TestViewProps) {
  // What is open stays open when the run goes on to the next test.
  const [view, setView] = useState<View>('preview');
  const [part, setPart] = useState<Part>('analysis');
  return <OneTest key={`${props.runId}-${props.testCaseId}`} {...props} view={view} setView={setView} part={part} setPart={setPart} />;
}

interface OneTestProps extends TestViewProps {
  view: View;
  setView: (view: View) => void;
  part: Part;
  setPart: (part: Part) => void;
}

function OneTest({ project, overview, session, tests, runId, testCaseId, busy, onRun, onAsk, onTest, onSettings, following, onLive, view, setView, part, setPart }: OneTestProps) {
  const [result, setResult] = useState<TestResultRecord | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<TestResultRecord[]>([]);
  const [environment, setEnvironment] = useState<string | null>(null);
  const { run, dialogs } = useTestRun(project, overview, onRun);

  const jobs = useRunJobs(session, project.id);
  const job = jobs.find((j) => j.job_type.endsWith('_execution') && Number(j.result_reference?.run_id) === runId && (j.status === 'running' || j.status === 'queued'));
  const going = Boolean(job) && !result;
  const filmed = job?.job_type === 'frontend_execution' && job.status === 'running' ? job : null;
  const step = useLiveStep(filmed?.id);
  const live = step?.test_case_id === testCaseId ? step : null;
  const follows = Boolean(following && filmed);

  // Opened while it ran: when the run goes on to the next test, so does the view.
  const wasLive = useRef(false);
  const nowId = step?.test_case_id;
  useEffect(() => {
    if (!nowId) return;
    if (nowId === testCaseId) wasLive.current = true;
    else if (wasLive.current) {
      wasLive.current = false;
      onLive?.();
    }
  }, [nowId, testCaseId, onLive]);

  useEffect(() => {
    // While it follows the run, the next test comes at once: no recording in between.
    if (result || follows) return;
    let left = false;
    const load = () =>
      getRunResults(runId)
        .then((all) => !left && setResult(all.find((r) => r.test_case_id === testCaseId) ?? null))
        .catch((err) => !left && setError(err instanceof Error ? err.message : 'The result could not be loaded.'));
    void load();
    const timer = going ? window.setInterval(() => void load(), 1500) : undefined;
    return () => {
      left = true;
      window.clearInterval(timer);
    };
  }, [runId, testCaseId, going, result, follows]);
  useEffect(() => {
    let left = false;
    getTestHistory(project.id, testCaseId)
      .then((all) => !left && setHistory(all))
      .catch(() => undefined); // The result itself is still there.
    return () => {
      left = true;
    };
  }, [project.id, testCaseId, result?.id]);

  const shownRun = result?.test_run_id ?? runId;
  useEffect(() => {
    let left = false;
    getRunById(shownRun)
      .then((r) => !left && setEnvironment(r.environment_name ?? null))
      .catch(() => undefined); // Only a name beside the date.
    return () => {
      left = true;
    };
  }, [shownRun]);

  const test = tests.find((t) => t.id === testCaseId);
  const definition = test?.structured_definition ?? {};
  const isApi = test?.module_type === 'backend';
  const sentences = isApi ? describeRequest(definition.request, definition.assertions) : (definition.steps ?? []).map(describeStep);
  const actions = actionsOf(result, live);
  const stateOfStep = (n: number): StepState => actions.find((a) => a.step === n)?.status ?? 'next';
  const network = live && !result
    ? live.network
    : rows(result?.response_snapshot?.captured_responses).map((r) => ({ method: String(r.method ?? 'GET'), url: String(r.url ?? ''), status: r.status == null ? null : Number(r.status), kind: String(r.resource_type ?? '') }));
  const lines = live && !result ? live.console : (result?.console_errors ?? []).map((e: unknown) => (typeof e === 'string' ? e : String((e as Row)?.message ?? '')));
  const video = result?.artifacts.find((a) => a.artifact_type === 'video');
  const shots = result?.artifacts.filter((a) => a.artifact_type === 'screenshot') ?? [];
  const last = shots[shots.length - 1];

  const title = plainTitle(test?.title ?? result?.test_title ?? 'A deleted test');
  const all = tests.filter((t) => t.approval_status !== 'rejected');
  const wrong = result?.status === 'failed' || result?.status === 'error';
  const openHistory = (h: TestResultRecord) => {
    setResult(h);
    setView('preview');
  };

  return (
    <div className="@container space-y-4">
      {dialogs}
      {error && <Notice tone="error">{error}</Notice>}
      {result && test?.approved_at && Date.parse(test.approved_at) > Date.parse(result.executed_at) && (
        <Notice tone="info">This test was changed after this run. The result below is of the version before. Run Test uses the new one.</Notice>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <StateBadge state={result ? (result.status === 'error' ? 'blocked' : result.status) : 'running'} text={!result && !live && !follows ? 'Waiting' : undefined} />
        <h3 className="min-w-0 flex-1 basis-60 text-base font-medium text-slate-900">{title}</h3>
        {filmed && !live && !follows && onLive && (
          <button type="button" onClick={onLive} className="flex h-9 shrink-0 items-center gap-2 rounded-lg bg-slate-900 px-3.5 text-sm font-medium text-white hover:bg-slate-700">
            <MonitorPlay className="h-4 w-4" aria-hidden="true" />
            Back to Live
          </button>
        )}
        {test && !job && (
          <div className="flex shrink-0 items-center gap-2">
            <button type="button" aria-label="Run Behavior" title="Screen size, logins and automatic runs" onClick={onSettings} className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50">
              <SlidersHorizontal className="h-4 w-4" />
            </button>
            <div className="flex h-9 rounded-lg bg-slate-900 text-sm font-medium text-white">
              <button type="button" disabled={busy} onClick={() => run([test])} className="flex items-center gap-2 rounded-l-lg px-3.5 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50">
                <Play className="h-4 w-4" aria-hidden="true" />
                Run Test
              </button>
              <Popover
                width={248}
                trigger={(props) => (
                  <button {...props} type="button" aria-label="More ways to run" disabled={busy} className="flex h-9 items-center rounded-r-lg border-l border-white/25 px-2 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50">
                    <ChevronDown className="h-4 w-4" />
                  </button>
                )}
              >
                {(close) => (
                  <button
                    type="button"
                    disabled={all.length === 0}
                    onClick={() => {
                      close();
                      run(all);
                    }}
                    className="flex w-full rounded-lg px-2.5 py-2 text-left text-sm text-slate-800 hover:bg-slate-100 disabled:text-slate-400"
                  >
                    Run all {all.length} tests
                  </button>
                )}
              </Popover>
            </div>
          </div>
        )}
      </div>

      <div className="wt-card grid overflow-hidden rounded-xl border border-slate-200 bg-white @3xl:h-[max(42rem,calc(100dvh-12.5rem))] @3xl:grid-cols-[minmax(15rem,3fr)_minmax(0,7.5fr)] @3xl:grid-rows-[minmax(0,1fr)]">
        <TestPlan test={test} sentences={sentences} locked={going} nowAt={live?.step ?? 0} onTest={onTest} stateOf={(n) => (isApi ? (result?.status === 'passed' ? 'passed' : 'next') : stateOfStep(n))} />

        {/* In a narrow panel the browser comes first, so nobody has to scroll to it. */}
        <div className="order-first flex min-h-0 min-w-0 flex-col @3xl:order-none">
          <div role="group" aria-label="What to show" className="flex h-11 shrink-0 items-center gap-1 overflow-x-auto border-b border-slate-100 px-1.5">
            {(
              [
                ['preview', 'Preview', null],
                ['code', 'Code', null],
                ['history', 'History', history.length],
              ] as const
            ).map(([name, label, n]) => (
              <button key={name} type="button" aria-pressed={view === name} onClick={() => setView(name)} className={tab(view === name)}>
                {label}
                {n !== null && (
                        <>
                          {' '}
                          <span className="text-slate-500">{n}</span>
                        </>
                      )}
              </button>
            ))}
          </div>
          {view === 'code' && <Code test={test} />}
          {view === 'history' &&
            (history.length === 0 ? (
              <Empty>This test has not ended yet.</Empty>
            ) : (
              <ul className="min-h-0 flex-1 divide-y divide-slate-100 overflow-y-auto">
                {history.map((h) => (
                  <li key={h.id}>
                    <button type="button" onClick={() => openHistory(h)} className="flex w-full items-center gap-3 px-3 py-2.5 text-left text-sm hover:bg-slate-50">
                      <StateBadge state={h.status === 'error' ? 'blocked' : h.status} />
                      <span className="flex-1 text-slate-800">{shortDateTime(h.executed_at)}</span>
                      <span className="text-xs text-slate-500">
                        Run #{h.test_run_id}
                        {h.id === result?.id ? ' · shown' : ''}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ))}
          {view === 'preview' && (
            <>
              {!isApi && (
                <TestPlayer
                  key={result?.id ?? 'live'}
                  site={project.name}
                  address={live && !result ? live.url : String(result?.response_snapshot?.final_url ?? result?.response_snapshot?.page_url ?? project.base_url)}
                  badge={going && (live || follows) ? <LiveBadge /> : undefined}
                  video={video && evidence(video.id)}
                  actions={actions}
                  live={going}
                  exact={isExact(result) || !result}
                  sentences={sentences}
                  moments={momentsOf(result)}
                  picture={
                    going && (live || follows) && job ? (
                      <LivePicture jobId={job.id} place={following} />
                    ) : last ? (
                      <img src={evidence(last.id)} alt="The page at the end of the test" className="absolute inset-0 h-full w-full object-contain" />
                    ) : (
                      <p className="absolute inset-0 flex items-center justify-center px-6 text-center text-sm text-slate-500">
                        {going ? 'This test has not started yet. Its browser shows here.' : 'No picture was recorded.'}
                      </p>
                    )
                  }
                />
              )}
              <div className="flex min-h-0 flex-col @3xl:min-h-52 @3xl:flex-1">
                <div role="tablist" aria-label="Details of the test" className="flex h-10 shrink-0 items-center gap-1 overflow-x-auto px-1.5">
                  {(
                    [
                      ['analysis', 'Analysis', null],
                      ['log', 'Run log', actions.length],
                      ['network', 'Network', network.length],
                      ['console', 'Console', lines.length],
                    ] as const
                  ).map(([name, label, n]) => (
                    <button key={name} type="button" role="tab" aria-selected={part === name} onClick={() => setPart(name)} className={tab(part === name)}>
                      {label}
                      {n !== null && (
                        <>
                          {' '}
                          <span className="text-slate-500">{n}</span>
                        </>
                      )}
                    </button>
                  ))}
                </div>
                <div className={`min-h-0 flex-1 overflow-y-auto max-@3xl:max-h-96 ${part === 'analysis' ? '' : 'px-3'}`}>
                  {part === 'analysis' && (
                    <>
                      <Analysis result={result} running={Boolean(live)} count={actions.filter((a) => a.status !== 'now').length} environment={environment} />
                      {!result && (
                        <div className="px-3">
                          <RunLog actions={actions} sentences={sentences} test={test} notes={[]} />
                        </div>
                      )}
                    </>
                  )}
                  {part === 'log' && <RunLog actions={actions} sentences={sentences} test={test} notes={result?.step_notes ?? []} />}
                  {part === 'network' && <Network lines={network} />}
                  {part === 'console' &&
                    (lines.length === 0 ? (
                      <Empty>No error in the console.</Empty>
                    ) : (
                      <ul className="divide-y divide-slate-100">
                        {lines.map((l, i) => (
                          <li key={i} className="break-words py-1.5 font-mono text-xs text-red-800">{l}</li>
                        ))}
                      </ul>
                    ))}
                </div>
                {result && wrong && (
                  <div className="grid shrink-0 gap-2 border-t border-slate-100 px-3 py-2 @md:grid-cols-3">
                    <button type="button" disabled={busy} onClick={() => onAsk(`Why did the test "${title}" fail? Find the cause.`)} className={ACTION}>
                      <Search className="h-4 w-4" aria-hidden="true" />
                      Find the Cause
                    </button>
                    <button type="button" disabled={busy} onClick={() => onAsk(`What went wrong in the test "${title}", and how do I fix it?`)} className={ACTION}>
                      <Lightbulb className="h-4 w-4" aria-hidden="true" />
                      Find a Fix
                    </button>
                    <BugTicket project={project} test={test} result={result} sentences={sentences} codeSource={overview?.code_source} />
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

const ACTION = 'flex h-9 items-center justify-center gap-2 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-900 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50';
