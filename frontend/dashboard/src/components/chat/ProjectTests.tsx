import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronDown, ChevronRight, ChevronsDownUp, ChevronsUpDown, Pencil, Play, Plus, Sparkles } from 'lucide-react';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { useBackgroundJobs } from '../../context/BackgroundJobsContext';
import { formatDateTime, shortAgo } from '../dateTime';
import { groupByCategory, plainTitle, testCode, testsInRuns, useCaseOf } from '../testing/grouping';
import { Badge, Button, LoadingState, Notice } from '../ui';
import { SheetsDrawing } from './LineDrawings';
import { EmptyList, FilterButton, SearchField, Separator, SortHeader } from './ListTools';
import { LoginBanner } from './LoginBanner';
import { StateBadge, StateBar, STATES, stateOf, type TestState } from './ResultParts';
import { useLatestResults } from './useLatestResults';
import { usePlaces } from './places';
import { mayRun, useTestRun } from './useTestRun';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;
const SHOWN_STATES: TestState[] = ['generated', 'running', 'passed', 'failed', 'blocked'];

export interface ProjectTestsProps {
  project: Project;
  overview: ProjectOverview | null;
  tests: TestCaseRecord[];
  busy: boolean;
  onRun: (ids: number[], confirmDestructive: boolean) => void;
  onPlan: () => void;
  /** Lets the user say what else to test. */
  onWritePlan: () => void;
  /** Opens what a test does, to change it. */
  onEdit: (testId: number) => void;
}

/** Every test of the project by use case, with how it ended the last time. All of them can run, or the ticked ones. */
export function ProjectTests({ project, overview, tests, busy, onRun, onPlan, onWritePlan, onEdit }: ProjectTestsProps) {
  const projectId = project.id;
  const { activeJobs } = useBackgroundJobs();
  const place = usePlaces(projectId);
  // The tests are loaded again after every run.
  const { latest, error } = useLatestResults(projectId, tests);
  const { run, dialogs } = useTestRun(project, overview, onRun);
  const [search, setSearch] = useState('');
  const [state, setState] = useState<TestState | null>(null);
  const [kind, setKind] = useState('');
  const [up, setUp] = useState(true);
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [ticked, setTicked] = useState<Set<number>>(new Set());

  const known = useMemo(() => tests.filter((t) => t.approval_status !== 'rejected'), [tests]);
  const rejected = tests.filter((t) => t.approval_status === 'rejected');
  const states = useMemo(() => {
    const held = testsInRuns(activeJobs, projectId);
    return new Map(known.map((t) => [t.id, stateOf(latest?.get(t.id), held.has(t.id))]));
  }, [known, latest, activeJobs, projectId]);
  const groups = useMemo(() => {
    const words = search.trim().toLowerCase();
    const shown = known.filter(
      (t) =>
        `${testCode(t)} ${t.title}`.toLowerCase().includes(words) &&
        (!state || states.get(t.id) === state) &&
        (!kind || t.module_type === kind)
    );
    shown.sort((a, b) => plainTitle(a.title).localeCompare(plainTitle(b.title)) * (up ? 1 : -1));
    return groupByCategory(shown, useCaseOf);
  }, [known, states, search, state, kind, up]);

  const idle = (t: TestCaseRecord) => mayRun(project, t) && states.get(t.id) !== 'running';
  const shown = groups.flatMap((g) => g.items).filter(idle);
  const chosen = known.filter((t) => ticked.has(t.id) && idle(t));
  const toRun = chosen.length > 0 ? chosen : shown;
  const atLogin = known.filter((t) => latest?.get(t.id)?.at_login && states.get(t.id) !== 'running');
  const allClosed = groups.length > 0 && groups.every((g) => closed.has(g.category));
  const count = (s: TestState) => [...states.values()].filter((v) => v === s).length;

  const tick = (items: TestCaseRecord[], on: boolean) =>
    setTicked((prev) => {
      const next = new Set(prev);
      for (const t of items) {
        if (on) next.add(t.id);
        else next.delete(t.id);
      }
      return next;
    });
  const tickBox = (label: string, items: TestCaseRecord[]) => {
    const possible = items.filter(idle);
    return (
      <input
        type="checkbox"
        aria-label={label}
        className="block"
        disabled={possible.length === 0}
        checked={possible.length > 0 && possible.every((t) => ticked.has(t.id))}
        onChange={(e) => tick(possible, e.target.checked)}
      />
    );
  };
  const loading = known.length === 0 && tests.length === 0 && (!overview || overview.tests > 0);
  const chip = (value: TestState | null, label: string, n: number, hint?: string) => (
    <button
      key={label}
      type="button"
      aria-pressed={state === value}
      title={hint}
      onClick={() => setState(value)}
      className={`whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs ${state === value ? 'bg-slate-200/70 font-medium text-slate-900' : 'text-slate-600 hover:bg-slate-100'}`}
    >
      {label} <span className="ml-0.5 tabular-nums text-slate-500">{n}</span>
    </button>
  );

  return (
    <div className="space-y-3">
      {dialogs}
      {latest && <LoginBanner project={project} login={overview?.login ?? null} blocked={atLogin.length} busy={busy} onRerun={() => run(atLogin)} />}
      {error && <Notice tone="error">{error}</Notice>}

      <div className="flex flex-wrap items-center gap-2">
        <SearchField label="Search Tests" value={search} onChange={setSearch} />
        <Separator />
        <FilterButton
          filters={[
            { label: 'Kind', value: kind, onChange: setKind, options: [{ value: '', label: 'All' }, { value: 'frontend', label: 'Website' }, { value: 'backend', label: 'API' }] },
          ]}
        />
        <div className="ml-auto flex items-center gap-2">
          <Button
            variant="secondary"
            className="w-9 !px-0"
            aria-label="Edit the ticked test"
            title={chosen.length === 1 ? 'Edit the ticked test' : 'Tick one test to edit it, or click its name'}
            disabled={chosen.length !== 1}
            icon={<Pencil className="h-4 w-4" />}
            onClick={() => onEdit(chosen[0].id)}
          />
          <Button variant="secondary" className="w-9 !px-0" aria-label="Test something else" title="Test something else" icon={<Plus className="h-4 w-4" />} onClick={onWritePlan} />
          <Button icon={<Play className="h-4 w-4" />} disabled={busy || toRun.length === 0} onClick={() => run(toRun)}>
            {chosen.length > 0 ? `Run ${chosen.length}` : `Run All ${toRun.length}`}
          </Button>
        </div>
      </div>

      <div role="group" aria-label="Latest status" className="flex gap-1 overflow-x-auto">
        {chip(null, 'All', known.length)}
        {SHOWN_STATES.map((s) => chip(s, STATES[s].label, count(s), STATES[s].hint))}
        {count('skipped') > 0 && chip('skipped', STATES.skipped.label, count('skipped'), STATES.skipped.hint)}
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-slate-200 text-xs text-slate-500">
            <tr>
              <th scope="col" className="w-9 py-2.5 pl-3">{tickBox('Tick all tests shown', shown)}</th>
              <th scope="col" className="w-32 px-2 font-normal">ID</th>
              <th scope="col" className="w-40 px-2 font-normal">Latest Status</th>
              <th scope="col" className="px-2 font-normal" aria-sort={up ? 'ascending' : 'descending'}>
                <SortHeader up={up} onToggle={() => setUp(!up)}>
                  Test Name
                </SortHeader>
              </th>
              <th scope="col" className="w-9 pr-2 text-right font-normal">
                <button
                  type="button"
                  aria-label={allClosed ? 'Open all use cases' : 'Close all use cases'}
                  title={allClosed ? 'Open all use cases' : 'Close all use cases'}
                  disabled={groups.length === 0}
                  onClick={() => setClosed(new Set(allClosed ? [] : groups.map((g) => g.category)))}
                  className="rounded p-1 align-middle hover:bg-slate-100 disabled:hover:bg-transparent"
                >
                  {allClosed || groups.length === 0 ? <ChevronsUpDown className="h-3.5 w-3.5" /> : <ChevronsDownUp className="h-3.5 w-3.5" />}
                </button>
              </th>
            </tr>
          </thead>
          {groups.map((group) => {
            const isOpen = !closed.has(group.category);
            return (
              <tbody key={group.category} aria-label={group.category}>
                <tr className="bg-slate-100/80">
                  <td className="rounded-l-lg pl-3">{tickBox(`All of ${group.category}`, group.items)}</td>
                  <th scope="rowgroup" colSpan={4} className="rounded-r-lg p-0 font-normal">
                    <button
                      type="button"
                      aria-expanded={isOpen}
                      onClick={() => setClosed((prev) => (isOpen ? new Set([...prev, group.category]) : new Set([...prev].filter((c) => c !== group.category))))}
                      className="flex w-full items-center gap-2 px-2 py-2 text-left"
                    >
                      {isOpen ? <ChevronDown className="h-3.5 w-3.5 text-slate-500" /> : <ChevronRight className="h-3.5 w-3.5 text-slate-500" />}
                      <span className="min-w-0 flex-1 truncate font-medium text-slate-900">{group.category}</span>
                      <span className="text-xs text-slate-600">{plural(group.items.length, 'test')}</span>
                      <StateBar states={group.items.map((t) => states.get(t.id) ?? 'generated')} />
                    </button>
                  </th>
                </tr>
                {isOpen &&
                  group.items.map((t) => {
                    const last = latest?.get(t.id);
                    const now = states.get(t.id) ?? 'generated';
                    const title = plainTitle(t.title);
                    return (
                      <tr key={t.id} className="border-b border-slate-100 last:border-b-0 hover:bg-slate-50">
                        <td className="py-3 pl-3">
                          <input
                            type="checkbox"
                            aria-label={title}
                            className="block"
                            disabled={!idle(t)}
                            title={mayRun(project, t) ? undefined : 'It changes data, so it never runs on the live site.'}
                            checked={idle(t) && ticked.has(t.id)}
                            onChange={(e) => tick([t], e.target.checked)}
                          />
                        </td>
                        <td className="max-w-36 truncate px-2 text-xs tabular-nums text-slate-500" title={testCode(t)}>{testCode(t)}</td>
                        <td className="whitespace-nowrap px-2">
                          {latest && <StateBadge state={now} />}
                          {last && now !== 'running' && (
                            <span className="ml-1.5 text-xs text-slate-500" title={formatDateTime(last.executed_at)}>
                              {' '}· {shortAgo(last.executed_at)}
                            </span>
                          )}
                        </td>
                        <td colSpan={2} className="min-w-52 px-2 py-3">
                          <Link to={place('case', { test: t.id })} className="mr-2 text-slate-900 hover:underline">
                            {title}
                          </Link>{' '}
                          {t.is_destructive && <Badge tone="amber">Changes data</Badge>}
                          {last?.cause && now !== 'running' && (
                            <span className={`mt-0.5 line-clamp-1 text-xs ${now === 'failed' ? 'text-red-700' : 'text-amber-800'}`}>{last.cause}</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
              </tbody>
            );
          })}
        </table>
      </div>

      {loading ? (
        <LoadingState title="Loading the tests" />
      ) : known.length === 0 ? (
        <EmptyList
          drawing={<SheetsDrawing />}
          title="No tests planned yet"
          text="WebTester plans tests for every use case it found, in plain English. You read them before anything runs."
          action={
            <Button icon={<Sparkles className="h-4 w-4" />} disabled={busy} onClick={onPlan}>
              Plan Tests
            </Button>
          }
        />
      ) : (
        groups.length === 0 && <p className="py-10 text-center text-sm text-slate-500">No test matches your search and filters.</p>
      )}

      {rejected.length > 0 && (
        <details className="text-sm text-slate-600">
          <summary className="cursor-pointer text-xs text-slate-500 hover:text-slate-800">{plural(rejected.length, 'test')} out of use</summary>
          <p className="mt-2 text-xs text-slate-500">They never run. Open one to use it again.</p>
          <ul className="mt-1 space-y-1">
            {rejected.map((t) => (
              <li key={t.id}>
                <Link to={place('case', { test: t.id })} className="text-slate-800 hover:underline">
                  {plainTitle(t.title)}
                </Link>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
