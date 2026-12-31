import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowRight, BookOpen, ChevronDown, ChevronRight, FileText, Lightbulb, Minus, Network, Play, RotateCw, TrendingUp, X } from 'lucide-react';
import { getRunResults, listBackendRuns, listFrontendRuns, type TestResultRecord, type TestRunRecord } from '../../api/executions';
import { listDiscoveredPages, type DiscoveredPage } from '../../api/frontendDiscovery';
import type { LatestResult, ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import type { DetailsTab } from '../chat/DetailsPanel';
import { MapDrawing } from '../chat/LineDrawings';
import { LoginHelp } from '../chat/LoginHelp';
import { StateBar, stateOf } from '../chat/ResultParts';
import { useLatestResults } from '../chat/useLatestResults';
import { useLogin } from '../chat/useLogin';
import { useTestRun } from '../chat/useTestRun';
import { formatDateTime, shortDate } from '../dateTime';
import { Badge, Button, Card, CardBody, CardHeader, ChoiceTabs, DataTable, LoadingState, Notice, type TableColumn } from '../ui';
import { Donut, type Slice } from './Donut';
import { groupByCategory, pageCategoryLabel, plainTitle, testCode, useCaseOf } from './grouping';
import { RunsChart } from './RunsChart';
import { testingPath } from './testingPaths';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;
const RUNS_SHOWN = 20;
const RUNS_COMPARED = 10;
// In this order neighbours stay apart for colour-blind readers too; what does not fit is "Other".
const USE_CASE_COLORS = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17'];
const OTHER_COLOR = '#94a3b8';

interface Troubled {
  id: number;
  module: 'frontend' | 'backend';
  title: string;
  ran: number;
  wrong: number;
}

/** Tests that did not always pass in these runs, the worst first. */
export function troubledTests(runs: TestRunRecord[], results: TestResultRecord[]): Troubled[] {
  const modules = new Map(runs.map((r) => [r.id, r.module_type === 'backend' ? ('backend' as const) : ('frontend' as const)]));
  const tests = new Map<number, Troubled>();
  for (const r of results) {
    if (r.status === 'skipped') continue;
    const t = tests.get(r.test_case_id) ?? {
      id: r.test_case_id, module: modules.get(r.test_run_id) ?? 'frontend', title: plainTitle(r.test_title ?? `Test #${r.test_case_id}`), ran: 0, wrong: 0,
    };
    t.ran += 1;
    if (r.status !== 'passed') t.wrong += 1;
    tests.set(r.test_case_id, t);
  }
  return [...tests.values()].filter((t) => t.wrong > 0).sort((a, b) => b.wrong - a.wrong || b.wrong / b.ran - a.wrong / a.ran).slice(0, 10);
}

interface NextStep {
  title: string;
  hint: string;
  label: string;
  /** What to tell the agent; where there is no conversation, `to` leads to one. */
  command?: string;
  to: string;
}

/** What helps this project most, the most urgent first. */
export function nextSteps(overview: ProjectOverview): NextStep[] {
  const home = `/?project=${overview.project_id}`;
  const wrong = overview.last_results ? overview.last_results.failed + overview.last_results.blocked : 0;
  const waiting = overview.tests - overview.approved_tests;
  const steps: (NextStep | false)[] = [
    wrong > 0 && {
      title: `${wrong} test${wrong === 1 ? '' : 's'} did not pass in the newest run`,
      hint: 'Find out whether the website or the test is wrong.', label: 'Look at the Failures', command: '/failures', to: home,
    },
    overview.tests === 0 && { title: 'There are no tests yet', hint: 'The agent reads the app and writes them. You choose.', label: 'Plan the Tests', command: '/plan', to: home },
    waiting > 0 && {
      title: `${waiting} test${waiting === 1 ? ' is' : 's are'} not approved`,
      hint: 'They never run before you approve them.', label: 'Review', to: testingPath('frontend', 'test-cases', { projectId: overview.project_id }),
    },
    overview.approved_tests > 0 && overview.runs === 0 && { title: 'The approved tests have never run', hint: 'Tests that change data are left out.', label: 'Run Them', command: '/run', to: home },
    !overview.documents.some((d) => d.kind === 'requirement') && {
      title: 'I do not know your requirements', hint: 'With them, tests check what the product should do, not only what it does.', label: 'Add Sources', to: `/sources?project=${overview.project_id}`,
    },
    overview.runs > 0 && overview.schedules === 0 && {
      title: 'Nothing runs by itself', hint: 'A schedule finds what breaks later.', label: 'Set a Schedule', to: `/schedules?project=${overview.project_id}`,
    },
  ];
  return steps.filter((s): s is NextStep => Boolean(s)).slice(0, 3);
}

// --- What to do -----------------------------------------------------------------------------------

function Step({ icon, title, hint, children }: { icon: ReactNode; title: string; hint: string; children: ReactNode }) {
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3.5">
      {icon}
      <div className="min-w-0 flex-1 basis-56">
        <p className="text-sm font-medium text-slate-900">{title}</p>
        <p className="mt-0.5 text-xs text-slate-500">{hint}</p>
      </div>
      {children}
    </li>
  );
}

const square = 'flex h-5 w-5 shrink-0 items-center justify-center rounded text-slate-900';

function WhatNext({ project, overview, atLogin, busy, onAsk }: { project: Project; overview: ProjectOverview; atLogin: number; busy: boolean; onAsk: (command: string) => void }) {
  const attempt = useLogin(project.id, overview.login);
  const { passed, failed, blocked } = overview.latest;
  const ran = passed + failed + blocked;
  const steps = nextSteps(overview).filter((s) => !(s.command === '/failures' && atLogin === failed + blocked)).slice(0, atLogin > 0 ? 2 : 3);
  return (
    <section aria-label="Next Steps">
      <h3 className="mb-2 text-sm font-medium text-slate-900">Next Steps</h3>
      <div className="wt-card overflow-hidden rounded-xl border border-slate-200 bg-white">
        <p className="wt-serif bg-slate-100 px-4 py-3 text-[15px] text-slate-600">
          WebTester has run <b className="font-medium text-slate-900">{ran} of your {plural(overview.tests, 'test')}</b>.{' '}
          <b className="font-medium text-slate-900">{passed} passed</b>
          {failed + blocked > 0 ? <> and <b className="font-medium text-slate-900">{failed + blocked} need you</b>.</> : '.'}
        </p>
        <ul className="divide-y divide-slate-100">
          {atLogin > 0 && (
            <Step
              icon={<span className={`${square} bg-amber-400`}><Minus className="h-3.5 w-3.5" aria-hidden="true" /></span>}
              title={`${plural(atLogin, 'test')} ${atLogin === 1 ? 'is' : 'are'} blocked at sign-in`}
              hint={overview.login ? 'The website did not accept the login. Updating it unblocks all of them.' : 'These tests need a login, and the project has none.'}
            >
              <Button size="sm" onClick={attempt.openBrowser}>
                {overview.login ? 'Update Test Account' : 'Add Test Account'}
              </Button>
            </Step>
          )}
          {steps.map((s) => (
            <Step
              key={s.title}
              icon={
                s.command === '/failures' ? (
                  <span className={`${square} bg-red-400`}><X className="h-3.5 w-3.5" aria-hidden="true" /></span>
                ) : (
                  <span className={`${square} bg-slate-100`}><Lightbulb className="h-3.5 w-3.5" aria-hidden="true" /></span>
                )
              }
              title={s.title}
              hint={s.hint}
            >
              {s.command ? (
                <Button size="sm" variant={atLogin > 0 ? 'secondary' : 'primary'} disabled={busy} onClick={() => onAsk(s.command!)}>
                  {s.label}
                </Button>
              ) : (
                <Link to={s.to} className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50">
                  {s.label}
                </Link>
              )}
            </Step>
          ))}
        </ul>
      </div>
      <LoginHelp project={project} login={overview.login} attempt={attempt} />
    </section>
  );
}

// --- Numbers --------------------------------------------------------------------------------------

function Numbers({ items }: { items: { value: string | number; label: string; hint: string }[] }) {
  return (
    <dl className="wt-card grid grid-cols-2 overflow-hidden rounded-xl border border-slate-200 bg-white sm:grid-cols-4">
      {items.map((i) => (
        <div key={i.label} className="-mb-px -mr-px flex flex-col border-b border-r border-slate-200 px-4 py-3.5">
          <dt className="order-2 mt-1 text-xs font-medium text-slate-900">{i.label}</dt>
          <dd className="wt-serif order-1 text-2xl text-slate-900">{i.value}</dd>
          <dd className="order-3 mt-0.5 text-xs text-slate-500">{i.hint}</dd>
        </div>
      ))}
    </dl>
  );
}

// --- Issues ---------------------------------------------------------------------------------------

export interface Issue {
  cause: string;
  failed: boolean;
  tests: TestCaseRecord[];
}

/** The tests that did not pass the last time, by cause; the cause of most of them first. */
export function openIssues(tests: TestCaseRecord[], latest: Map<number, LatestResult>): Issue[] {
  const wrong = tests.filter((t) => latest.get(t.id)?.cause);
  return groupByCategory(wrong, (t) => latest.get(t.id)!.cause!)
    .map(({ category, items }) => ({ cause: category, failed: items.some((t) => latest.get(t.id)!.status === 'failed'), tests: items }))
    .sort((a, b) => b.tests.length - a.tests.length);
}

const CHIPS = 3;

function IssueRow({ issue, latest, projectId, busy, onRerun }: { issue: Issue; latest: Map<number, LatestResult>; projectId: number; busy: boolean; onRerun: () => void }) {
  const [open, setOpen] = useState(false);
  const shown = open ? issue.tests : issue.tests.slice(0, CHIPS);
  return (
    <li className="px-4 py-3.5">
      <div className="flex items-center gap-3">
        <span className={`${square} ${issue.failed ? 'bg-red-400' : 'bg-amber-400'}`}>
          {issue.failed ? <X className="h-3.5 w-3.5" role="img" aria-label="Failed" /> : <Minus className="h-3.5 w-3.5" role="img" aria-label="Blocked" />}
        </span>
        <p className="min-w-0 flex-1 text-sm font-medium text-slate-900">{issue.cause}</p>
        <Badge tone="neutral">{plural(issue.tests.length, 'test')}</Badge>
        <button type="button" aria-label={`Run again: ${issue.cause}`} title="Run these tests again" disabled={busy} onClick={onRerun} className="rounded p-1 text-slate-700 hover:bg-slate-100 disabled:opacity-40">
          <RotateCw className="h-3.5 w-3.5" />
        </button>
        <button type="button" aria-label={`Tests: ${issue.cause}`} aria-expanded={open} onClick={() => setOpen(!open)} className="rounded p-1 text-slate-500 hover:bg-slate-100">
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </button>
      </div>
      <ul className={`mt-2 flex gap-1.5 pl-8 ${open ? 'flex-col items-start' : 'flex-wrap'}`}>
        {shown.map((t) => (
          <li key={t.id} className="max-w-full">
            <Link
              to={testingPath(t.module_type, 'execution', { projectId, id: latest.get(t.id)?.run_id })}
              title={plainTitle(t.title)}
              className={`flex items-baseline gap-1.5 rounded-md border border-slate-200 px-2 py-0.5 text-xs text-slate-800 hover:bg-slate-50 ${open ? '' : 'max-w-60'}`}
            >
              <span className="shrink-0 text-[11px] text-slate-500">{testCode(t)}</span>
              <span className={open ? '' : 'truncate'}>{plainTitle(t.title)}</span>
            </Link>
          </li>
        ))}
        {!open && issue.tests.length > CHIPS && <li className="self-center text-xs text-slate-500">+{issue.tests.length - CHIPS} more</li>}
      </ul>
    </li>
  );
}

// --- Use cases ------------------------------------------------------------------------------------

const route = (address: string) => address.split(/[?#]/)[0].replace(/\/+$/, '') || '/';

/** Kinds of pages that were found, but that no test opens. */
export function untestedPages(pages: DiscoveredPage[], tests: TestCaseRecord[]): { category: string; pages: number }[] {
  const tested = new Set(
    tests.flatMap((t) => [t.target_identifier, t.structured_definition?.start_url, ...(t.structured_definition?.steps ?? []).map((s) => s.url)])
      .filter((a): a is string => typeof a === 'string')
      .map((a) => route(a.replace(/^https?:\/\/[^/]+/, ''))),
  );
  return groupByCategory(pages, (p) => p.category ?? 'other')
    .filter((g) => g.items.every((p) => !tested.has(route(p.route_path))))
    .map((g) => ({ category: pageCategoryLabel(g.category), pages: new Set(g.items.map((p) => route(p.route_path))).size }));
}

type Coverage = 'all' | 'covered' | 'planned' | 'gap';

function UseCases({ project, tests, latest, onTests }: { project: Project; tests: TestCaseRecord[]; latest: Map<number, LatestResult>; onTests: () => void }) {
  const [show, setShow] = useState<Coverage>('all');
  const [pages, setPages] = useState<DiscoveredPage[]>([]);
  useEffect(() => {
    let left = false;
    listDiscoveredPages(project.id)
      .then((found) => !left && setPages(found))
      .catch(() => undefined); // Then no gaps are named.
    return () => {
      left = true;
    };
  }, [project.id]);

  const groups = groupByCategory(tests, useCaseOf).map((g) => {
    const results = g.items.flatMap((t) => latest.get(t.id) ?? []);
    const n = (status: string) => results.filter((r) => r.status === status).length;
    const last = results.map((r) => r.executed_at).sort().at(-1);
    return {
      name: g.category, kind: results.length > 0 ? ('covered' as const) : ('planned' as const), tests: g.items,
      text: [
        plural(g.items.length, 'test'),
        ...(last
          ? [`${n('passed')} passed`, n('failed') > 0 && `${n('failed')} failed`, n('error') > 0 && `${n('error')} blocked`, `${Math.round((n('passed') / results.length) * 100)}% pass rate`, `Last run ${shortDate(last)}`]
          : ['not run yet']),
      ].filter(Boolean).join(' · '),
    };
  });
  const gaps = untestedPages(pages, tests).map((g) => ({ name: g.category, kind: 'gap' as const, tests: [] as TestCaseRecord[], text: `${plural(g.pages, 'page')} found · no test opens ${g.pages === 1 ? 'it' : 'them'}` }));
  const rows = [...groups, ...gaps].filter((r) => show === 'all' || r.kind === show);

  const bySize = [...groups].sort((a, b) => b.tests.length - a.tests.length);
  // One more fits when there is nothing left for "Other".
  const named = bySize.length <= USE_CASE_COLORS.length ? bySize : bySize.slice(0, USE_CASE_COLORS.length - 1);
  const rest = bySize.slice(named.length).reduce((n, g) => n + g.tests.length, 0);
  const useCases: Slice[] = [
    ...named.map((g, i) => ({ label: g.name, value: g.tests.length, color: USE_CASE_COLORS[i] })),
    ...(rest > 0 ? [{ label: `${bySize.length - named.length} others`, value: rest, color: OTHER_COLOR }] : []),
  ];
  const status = (s: string) => tests.filter((t) => latest.get(t.id)?.status === s).length;
  const results: Slice[] = [
    { label: 'Passed', value: status('passed'), color: '#10b981' },
    { label: 'Failed', value: status('failed'), color: '#e11d48' },
    { label: 'Blocked', value: status('error'), color: '#d97706' },
    { label: 'Not run yet', value: tests.filter((t) => !latest.has(t.id)).length, color: OTHER_COLOR },
    { label: 'Skipped', value: status('skipped'), color: '#cbd5e1' },
  ].filter((s) => s.value > 0);

  return (
    <section aria-label="Use Case Coverage" className="space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-medium text-slate-900">Use Case Coverage</h3>
        <button type="button" onClick={onTests} className="flex items-center gap-1 text-xs font-medium text-slate-900 hover:underline">
          Test Cases <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
      <div className="wt-card space-y-8 rounded-xl border border-slate-200 bg-white p-5">
        <Donut title="Tests by use case" total={groups.length} unit={groups.length === 1 ? 'use case' : 'use cases'} slices={useCases} count={(n) => plural(n, 'test')} />
        <Donut title="Tests by latest result" total={tests.length} unit={tests.length === 1 ? 'test' : 'tests'} slices={results} count={(n) => plural(n, 'test')} />
      </div>
      <ChoiceTabs<Coverage>
        label="Coverage"
        value={show}
        onChange={setShow}
        options={[
          { value: 'all', label: 'All' },
          { value: 'covered', label: 'Covered' },
          { value: 'planned', label: 'Planned' },
          { value: 'gap', label: 'Gap' },
        ]}
      />
      <div className="wt-card overflow-hidden rounded-xl border border-slate-200 bg-white">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-slate-200 bg-slate-50 text-xs text-slate-500">
            <tr>
              <th scope="col" className="px-4 py-2 font-normal">Use Case</th>
              <th scope="col" className="w-36 px-4 font-normal">Latest Results</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.map((r) => (
              <tr key={`${r.kind}-${r.name}`}>
                <td className="px-4 py-2.5">
                  <p className="font-medium text-slate-900">{r.name}</p>
                  <p className="mt-0.5 text-xs text-slate-500">{r.text}</p>
                </td>
                <td className="px-4">
                  {r.kind === 'gap' ? <span className="text-xs text-slate-500">No test</span> : <StateBar className="w-28" states={r.tests.map((t) => stateOf(t, latest.get(t.id), false))} />}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && (
          <p className="px-4 py-8 text-center text-sm text-slate-500">{show === 'gap' ? 'Every kind of page that was found has a test.' : 'Nothing here.'}</p>
        )}
      </div>
    </section>
  );
}

const GUIDE = [
  { icon: BookOpen, title: 'Analyze sources', text: 'We read what you connected (site, code, docs) and build an understanding of your product.' },
  { icon: Network, title: 'Map your use cases', text: 'We read your sources and lay out the features and flows worth testing.' },
  { icon: Play, title: 'Generate & Run', text: 'The agent writes the tests in plain words. You approve them, and a real browser runs them.' },
  { icon: FileText, title: 'Review & re-run', text: 'Results, failures, and what to fix next show up right here.' },
];

/** Before the first finished run: how the work goes, and the step that comes next. */
function FirstSteps({ overview, busy, onAsk }: { overview: ProjectOverview; busy: boolean; onAsk?: (command: string) => void }) {
  const navigate = useNavigate();
  const home = `/?project=${overview.project_id}`;
  const ask = (command: string) => () => (onAsk ? onAsk(command) : navigate(home));
  const next =
    overview.tests === 0
      ? { label: 'Plan Tests', go: ask('/plan') }
      : overview.approved_tests === 0
        ? { label: 'Review Tests', go: () => navigate(`${home}&tab=tests`) }
        : { label: 'Run Tests', go: ask('/run') };
  return (
    <div className="mx-auto max-w-md py-10">
      <MapDrawing />
      <h3 className="mt-6 text-sm font-medium text-slate-900">Map your product, then test it</h3>
      <ol className="mt-5 rounded-xl bg-slate-100 px-4 pt-4">
        {GUIDE.map(({ icon: Icon, title, text }, i) => (
          <li key={title} className="relative flex gap-3 pb-5">
            {i < GUIDE.length - 1 && <span className="absolute bottom-1 left-3.5 top-9 w-px bg-slate-300" aria-hidden="true" />}
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-emerald-800">
              <Icon className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
            <div>
              <p className="text-sm font-medium text-slate-900">{title}</p>
              <p className="mt-0.5 text-xs leading-relaxed text-slate-500">{text}</p>
            </div>
          </li>
        ))}
      </ol>
      <Button className="mt-7" disabled={busy} onClick={next.go}>
        {next.label}
        <ArrowRight className="h-4 w-4" aria-hidden="true" />
      </Button>
    </div>
  );
}

export interface ProjectInsightsProps {
  project: Project;
  overview: ProjectOverview | null;
  tests: TestCaseRecord[];
  busy: boolean;
  onAsk: (command: string) => void;
  onRun: (ids: number[], confirmDestructive: boolean) => void;
  onTab: (tab: DetailsTab) => void;
}

/** How the tests of a project are doing, and what to do next. */
export function ProjectInsights({ project, overview, tests, busy, onAsk, onRun, onTab }: ProjectInsightsProps) {
  const projectId = project.id;
  const [runs, setRuns] = useState<TestRunRecord[] | null>(null);
  const [troubled, setTroubled] = useState<Troubled[]>([]);
  const [runsError, setRunsError] = useState<string | null>(null);
  const { latest, error: resultsError } = useLatestResults(projectId, tests);
  const { run, dialogs } = useTestRun(project, overview, onRun);
  const error = runsError ?? resultsError;

  useEffect(() => {
    let left = false;
    setRunsError(null);
    void (async () => {
      try {
        const lists = await Promise.all([listFrontendRuns(projectId), listBackendRuns(projectId)]);
        const ended = lists.flat().filter((r) => r.status === 'completed' && r.total_tests > 0).sort((a, b) => b.id - a.id);
        if (left) return;
        setRuns(ended.slice(0, RUNS_SHOWN));
        const compared = ended.slice(0, RUNS_COMPARED);
        const results = await Promise.all(compared.map((r) => getRunResults(r.id)));
        if (!left) setTroubled(troubledTests(compared, results.flat()));
      } catch (err) {
        if (!left) setRunsError(err instanceof Error ? err.message : 'The results could not be loaded.');
      }
    })();
    return () => {
      left = true;
    };
    // The tests are loaded again after every run.
  }, [projectId, tests]);

  const known = useMemo(() => tests.filter((t) => t.approval_status !== 'rejected'), [tests]);
  const issues = useMemo(() => openIssues(known, latest ?? new Map()), [known, latest]);

  if (overview && runs?.length === 0) return <FirstSteps overview={overview} busy={busy} onAsk={onAsk} />;
  if (!overview || !runs || !latest) return error ? <Notice tone="error">{error}</Notice> : <LoadingState title="Loading the results" />;

  const last = overview.last_results;
  const ran = last ? last.passed + last.failed + last.blocked : 0;
  const changed = (change: string) => known.filter((t) => latest.get(t.id)?.change === change).length;
  const wrong = issues.reduce((n, i) => n + i.tests.length, 0);
  const columns: TableColumn<Troubled>[] = [
    {
      key: 'title',
      header: 'Test',
      render: (t) => (
        <Link className="font-medium text-slate-900 hover:text-blue-700 hover:underline" to={testingPath(t.module, 'test-cases', { projectId, id: t.id })}>
          {t.title}
        </Link>
      ),
    },
    { key: 'wrong', header: 'Did not pass', render: (t) => <span className="tabular-nums">{t.wrong} of {t.ran}</span> },
    {
      key: 'kind',
      header: 'What it means',
      render: (t) => (t.wrong === t.ran ? <Badge tone="red">Never passed</Badge> : <Badge tone="amber">Sometimes passes</Badge>),
    },
  ];

  return (
    <div className="mx-auto max-w-2xl space-y-8">
      {dialogs}
      {error && <Notice tone="error">{error}</Notice>}
      <WhatNext project={project} overview={overview} atLogin={known.filter((t) => latest.get(t.id)?.at_login).length} busy={busy} onAsk={onAsk} />

      <section aria-label="Latest run" className="space-y-3">
        <h3 className="text-sm font-medium text-slate-900">Latest run</h3>
        <Numbers
          items={[
            { value: ran ? `${Math.round(((last?.passed ?? 0) / ran) * 100)}%` : '—', label: 'Pass Rate', hint: `${last?.passed ?? 0} of ${plural(ran, 'test')} that ran` },
            { value: issues.length, label: 'Open Issues', hint: `${plural(wrong, 'test')} behind them` },
            { value: changed('recovered'), label: 'Passing Again', hint: 'did not pass before' },
            { value: changed('broke'), label: 'Regressions', hint: 'passed, then failed' },
          ]}
        />
        {runs.length === 1 ? (
          <p className="flex items-center gap-2.5 rounded-xl border border-dashed border-slate-300 px-4 py-2.5 text-xs text-slate-600">
            <TrendingUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            Trends need a second run. So far there is one, on {formatDateTime(runs[0].created_at)}.
          </p>
        ) : (
          <Card>
            <CardHeader title="Results of each run" description="Number of tests" />
            <CardBody>
              <RunsChart runs={runs} />
            </CardBody>
          </Card>
        )}
      </section>

      {issues.length > 0 && (
        <section aria-label="Issues to Fix">
          <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-4">
            <h3 className="text-sm font-medium text-slate-900">Issues to Fix · {issues.length}</h3>
            <p className="text-xs text-slate-500">Grouped by cause, most tests first.</p>
          </div>
          <ul className="wt-card divide-y divide-slate-100 rounded-xl border border-slate-200 bg-white">
            {issues.map((i) => (
              <IssueRow key={i.cause} issue={i} latest={latest} projectId={projectId} busy={busy} onRerun={() => run(i.tests)} />
            ))}
          </ul>
        </section>
      )}

      <UseCases project={project} tests={known} latest={latest} onTests={() => onTab('tests')} />

      {runs.length > 1 && troubled.length > 0 && (
        <Card>
          <CardHeader
            title="Tests that did not always pass"
            description={`In the last ${Math.min(runs.length, RUNS_COMPARED)} runs. A test that only sometimes passes is often unstable itself.`}
          />
          <DataTable flush columns={columns} data={troubled} rowKey={(t) => t.id} />
        </Card>
      )}
    </div>
  );
}
