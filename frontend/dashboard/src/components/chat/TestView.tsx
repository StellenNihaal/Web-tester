import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Check, CheckCheck, Circle, Clock, Globe, Keyboard, Loader2, MousePointerClick, RotateCw, X, type LucideIcon } from 'lucide-react';
import type { ChatSession, LiveStep } from '../../api/chatApi';
import { getRunResults, type TestResultRecord } from '../../api/executions';
import { getTestHistory, type ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { shortDateTime } from '../dateTime';
import { describeRequest, describeStep } from '../testing/describeTest';
import { plainTitle } from '../testing/grouping';
import { Button, ChoiceTabs, Notice } from '../ui';
import { BrowserFrame, LiveBadge } from './BrowserFrame';
import { LivePicture, useLiveStep } from './LiveParts';
import { StateBadge } from './ResultParts';
import { useTestRun } from './useTestRun';

type StepState = 'passed' | 'failed' | 'error' | 'not_run' | 'now' | 'next';
type Row = Record<string, unknown>;
const rows = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((v): v is Row => Boolean(v) && typeof v === 'object') : []);

const PRIORITY: Record<TestCaseRecord['severity'], { label: string; dot: string }> = {
  critical: { label: 'Critical', dot: 'bg-red-600' },
  high: { label: 'High', dot: 'bg-orange-500' },
  medium: { label: 'Medium', dot: 'bg-amber-400' },
  low: { label: 'Low', dot: 'bg-slate-400' },
};

function kindOf(action: unknown): { icon: LucideIcon; label: string } {
  const name = String(action ?? '');
  if (name === 'navigate') return { icon: Globe, label: 'Navigate' };
  if (/^(assert_|check_responsive)/.test(name)) return { icon: CheckCheck, label: 'Check' };
  if (/^wait_/.test(name)) return { icon: Clock, label: 'Wait' };
  if (/^(fill|type|clear|press|select)/.test(name)) return { icon: Keyboard, label: 'Type' };
  if (/^(click|double_click|check|uncheck|toggle|hover)$/.test(name)) return { icon: MousePointerClick, label: 'Click' };
  return { icon: Circle, label: 'Step' };
}

function StateIcon({ state }: { state: StepState }) {
  if (state === 'now') return <Loader2 className="h-4 w-4 animate-spin text-sky-700" role="img" aria-label="Running" />;
  if (state === 'passed') return <Check className="h-4 w-4 text-emerald-600" role="img" aria-label="Worked" />;
  if (state === 'failed' || state === 'error') return <X className="h-4 w-4 text-red-600" role="img" aria-label="Did not work" />;
  return <Circle className="h-4 w-4 text-slate-300" role="img" aria-label="Not done" />;
}

interface Action {
  step: number;
  status: StepState;
  at: number | null;
  ms: number | null;
}

/** The steps that were done, from the running test or from its saved result. */
function actionsOf(result: TestResultRecord | null, live: LiveStep | null): Action[] {
  if (live && !result) {
    const done: Action[] = live.log.map((a) => ({ step: a.step, status: a.status, at: a.at, ms: a.ms }));
    return live.step > done.length ? [...done, { step: live.step, status: 'now', at: null, ms: null }] : done;
  }
  const timing = rows((result?.response_snapshot?.timing_breakdown as Row | undefined)?.step_timings);
  const outcomes = result?.step_outcomes ?? [];
  let at = 0;
  return outcomes.flatMap((status, i) => {
    if (status === 'not_run') return [];
    const ms = Number(timing.find((t) => t.step === i + 1)?.duration_ms ?? 0);
    const began = at;
    at += ms / 1000;
    return [{ step: i + 1, status: status as StepState, at: timing.length > 0 ? began : null, ms: timing.length > 0 ? ms : null }];
  });
}

function Timeline({ actions, network, console: lines }: { actions: Action[]; network: number; console: number }) {
  const known = actions.filter((a) => a.ms !== null);
  if (known.length === 0) return null;
  const color = { passed: 'bg-emerald-500', failed: 'bg-red-500', error: 'bg-amber-400', now: 'bg-sky-400', next: 'bg-slate-200', not_run: 'bg-slate-200' };
  return (
    <div className="space-y-1" role="img" aria-label={`Timeline of ${known.length} steps, ${network} requests, ${lines} console messages`}>
      <div className="flex h-6 gap-0.5">
        {known.map((a) => (
          <span
            key={a.step}
            title={`Step ${a.step}: ${((a.ms ?? 0) / 1000).toFixed(1)} s`}
            style={{ flexGrow: Math.max(a.ms ?? 0, 150) }}
            className={`flex min-w-4 basis-0 items-center justify-center rounded text-[10px] font-medium text-white ${color[a.status]}`}
          >
            {a.step}
          </span>
        ))}
      </div>
    </div>
  );
}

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

function Analysis({ result, running, count }: { result: TestResultRecord | null; running: boolean; count: number }) {
  if (!result) {
    return <p className="py-3 text-sm text-slate-600">{running ? `Running · ${count} action${count === 1 ? '' : 's'} so far. What it means is said here when the test has ended.` : 'This test waits for its turn.'}</p>;
  }
  const said = result.explanation ?? result.error_description ?? result.actual_result;
  return (
    <div className="space-y-3 py-3 text-sm text-slate-800">
      <p className="whitespace-pre-line break-words">{said || 'All checks passed.'}</p>
      {result.review && (
        <div className="rounded-lg bg-slate-50 px-3 py-2.5">
          <p className="font-medium text-slate-900">
            Was the goal reached? {{ yes: 'Yes', no: 'No', unsure: 'Not certain' }[result.review.goal_reached]}
          </p>
          <p className="mt-0.5 text-slate-600">{result.review.reason}</p>
          {result.review.evidence && <p className="mt-0.5 text-xs text-slate-500">The website said: “{result.review.evidence}”</p>}
          <p className="mt-1 text-xs text-slate-500">This is the opinion of the AI. The video shows what really happened.</p>
        </div>
      )}
    </div>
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

function Goal({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 180;
  return (
    <div>
      <p className={`break-words text-sm text-slate-800 ${long && !open ? 'line-clamp-3' : ''}`}>{text}</p>
      {long && (
        <button type="button" onClick={() => setOpen(!open)} className="mt-1 text-xs font-medium text-slate-600 hover:text-slate-900">
          {open ? 'Show less' : 'Show more'}
        </button>
      )}
    </div>
  );
}

const Fact = ({ label, children }: { label: string; children: ReactNode }) => (
  <div>
    <h4 className="mb-1 text-xs text-slate-500">{label}</h4>
    {children}
  </div>
);

export interface TestViewProps {
  project: Project;
  overview: ProjectOverview | null;
  session: ChatSession | null;
  tests: TestCaseRecord[];
  runId: number;
  testCaseId: number;
  busy: boolean;
  onRun: (ids: number[], confirmDestructive: boolean) => void;
}

/** One test of a run: its plan on the left; on the right the browser, live while it runs, and what happened. */
export function TestView({ project, overview, session, tests, runId, testCaseId, busy, onRun }: TestViewProps) {
  const [result, setResult] = useState<TestResultRecord | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<TestResultRecord[]>([]);
  const [view, setView] = useState<'preview' | 'history'>('preview');
  const [part, setPart] = useState<'analysis' | 'log' | 'network' | 'console'>('analysis');
  const { run, dialogs } = useTestRun(project, overview, onRun);

  const job = session?.jobs.find((j) => j.job_type.endsWith('_execution') && Number(j.result_reference?.run_id) === runId && (j.status === 'running' || j.status === 'queued'));
  const going = Boolean(job) && !result;
  const step = useLiveStep(going && job?.job_type === 'frontend_execution' && job.status === 'running' ? job.id : null);
  const live = step?.test_case_id === testCaseId ? step : null;

  useEffect(() => {
    if (result) return;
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
  }, [runId, testCaseId, going, result]);
  useEffect(() => {
    let left = false;
    getTestHistory(project.id, testCaseId)
      .then((all) => !left && setHistory(all))
      .catch(() => undefined); // The result itself is still there.
    return () => {
      left = true;
    };
  }, [project.id, testCaseId, result?.id]);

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

  // The step that runs stays in view, without moving the page.
  const list = useRef<HTMLOListElement>(null);
  const nowAt = live?.step ?? 0;
  useEffect(() => {
    const row = list.current?.children[nowAt - 1] as HTMLElement | undefined;
    if (row && list.current) list.current.scrollTop = row.offsetTop - list.current.clientHeight / 2;
  }, [nowAt]);

  return (
    <div className="@container space-y-4">
      {dialogs}
      {error && <Notice tone="error">{error}</Notice>}
      <div className="flex flex-wrap items-center gap-3">
        <StateBadge state={result ? (result.status === 'error' ? 'blocked' : result.status) : 'running'} text={!result && !live ? 'Waiting' : undefined} />
        <h3 className="min-w-0 flex-1 text-base font-medium text-slate-900">{plainTitle(test?.title ?? result?.test_title ?? 'A deleted test')}</h3>
        {test && !going && (
          <Button size="sm" variant="secondary" disabled={busy} icon={<RotateCw className="h-3.5 w-3.5" />} onClick={() => run([test])}>
            Run Again
          </Button>
        )}
      </div>

      <div className="grid gap-5 @3xl:grid-cols-[17rem_minmax(0,1fr)]">
        <section aria-label="Test plan" className="min-w-0 space-y-4">
          <h4 className="flex items-baseline justify-between text-sm font-medium text-slate-900">
            Test plan
            <span className="text-xs font-normal text-slate-500">{sentences.length} step{sentences.length === 1 ? '' : 's'}</span>
          </h4>
          {test && (
            <>
              <Fact label="Priority">
                <p className="flex items-center gap-2 text-sm text-slate-900">
                  <span className={`h-2 w-2 rounded-full ${PRIORITY[test.severity]?.dot ?? 'bg-slate-400'}`} aria-hidden="true" />
                  {PRIORITY[test.severity]?.label ?? test.severity}
                </p>
              </Fact>
              <Fact label="Goal">
                <Goal text={[test.description, test.expected_result && `Expected: ${test.expected_result}`].filter(Boolean).join(' ')} />
              </Fact>
            </>
          )}
          <Fact label="Steps">
            <ol ref={list} aria-label="Steps" className="relative space-y-0.5 @3xl:max-h-[30rem] @3xl:overflow-y-auto">
              {sentences.map((sentence, i) => {
                const state = isApi ? (result?.status === 'passed' ? 'passed' : 'next') : stateOfStep(i + 1);
                const { icon: Icon, label } = isApi ? { icon: Circle, label: 'Step' } : kindOf(definition.steps?.[i]?.action);
                return (
                  <li
                    key={i}
                    aria-current={state === 'now' ? 'step' : undefined}
                    className={`flex items-start gap-2.5 rounded-lg px-2 py-1.5 text-sm ${state === 'now' ? 'bg-sky-50 font-medium' : ''} ${state === 'failed' || state === 'error' ? 'bg-red-50' : ''}`}
                  >
                    <Icon className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" role="img" aria-label={label} />
                    <span className="min-w-0 flex-1 break-words text-slate-800">{sentence}</span>
                    <span className="mt-0.5 shrink-0"><StateIcon state={state} /></span>
                  </li>
                );
              })}
            </ol>
          </Fact>
        </section>

        <div className="min-w-0 space-y-3">
          <ChoiceTabs<'preview' | 'history'>
            label="What to show"
            value={view}
            onChange={setView}
            options={[
              { value: 'preview', label: 'Preview' },
              { value: 'history', label: `History ${history.length}` },
            ]}
          />
          {view === 'history' ? (
            history.length === 0 ? (
              <Empty>This test has not ended yet.</Empty>
            ) : (
              <ul className="wt-card divide-y divide-slate-100 rounded-xl border border-slate-200 bg-white">
                {history.map((h) => (
                  <li key={h.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setResult(h);
                        setView('preview');
                      }}
                      className="flex w-full items-center gap-3 px-4 py-2.5 text-left text-sm hover:bg-slate-50"
                    >
                      <StateBadge state={h.status === 'error' ? 'blocked' : h.status} />
                      <span className="flex-1 text-slate-800">{shortDateTime(h.executed_at)}</span>
                      <span className="text-xs text-slate-500">Run #{h.test_run_id}{h.id === result?.id ? ' · shown' : ''}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )
          ) : (
            <>
              {!isApi && (
                <BrowserFrame
                  address={live && !result ? live.url : String(result?.response_snapshot?.final_url ?? result?.response_snapshot?.page_url ?? project.base_url)}
                  state={going && live ? <LiveBadge /> : result ? (video ? 'Recording' : 'Last picture') : 'Not started'}
                >
                  {going && live && job ? (
                    <LivePicture jobId={job.id} />
                  ) : video ? (
                    <video key={video.id} src={`/api/api/v1/evidence/${video.id}`} poster={last && `/api/api/v1/evidence/${last.id}`} controls muted className="h-full w-full bg-black object-contain" />
                  ) : last ? (
                    <img src={`/api/api/v1/evidence/${last.id}`} alt="The page at the end of the test" className="h-full w-full object-contain object-top" />
                  ) : (
                    <p className="absolute inset-0 flex items-center justify-center px-6 text-center text-sm text-slate-500">
                      {going ? 'This test has not started yet. Its browser shows here.' : 'No picture was recorded.'}
                    </p>
                  )}
                </BrowserFrame>
              )}
              <Timeline actions={actions} network={network.length} console={lines.length} />
              <div className="wt-card rounded-xl border border-slate-200 bg-white px-4 pb-3 pt-2">
                <div role="tablist" aria-label="Details of the test" className="flex gap-1 overflow-x-auto border-b border-slate-100 pb-2 text-sm">
                  {(
                    [
                      ['analysis', 'Analysis', null],
                      ['log', 'Run log', actions.length],
                      ['network', 'Network', network.length],
                      ['console', 'Console', lines.length],
                    ] as const
                  ).map(([name, label, n]) => (
                    <button
                      key={name}
                      type="button"
                      role="tab"
                      aria-selected={part === name}
                      onClick={() => setPart(name)}
                      className={`whitespace-nowrap rounded-lg px-2.5 py-1 ${part === name ? 'bg-slate-100 font-medium text-slate-900' : 'text-slate-600 hover:bg-slate-50'}`}
                    >
                      {label}
                      {n !== null && (
                        <>
                          {' '}
                          <span className="text-xs text-slate-500">{n}</span>
                        </>
                      )}
                    </button>
                  ))}
                </div>
                <div className="max-h-80 overflow-y-auto">
                  {part === 'analysis' && (
                    <>
                      <Analysis result={result} running={Boolean(live)} count={actions.filter((a) => a.status !== 'now').length} />
                      {!result && <RunLog actions={actions} sentences={sentences} test={test} notes={[]} />}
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
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
