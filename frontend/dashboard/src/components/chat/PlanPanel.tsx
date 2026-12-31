import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Circle, CircleDot, Disc, Info, Pencil, Play } from 'lucide-react';
import type { ChatSession } from '../../api/chatApi';
import type { LoginState } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { groupByCategory, plainTitle, testCategoryLabel } from '../testing/grouping';
import { PlainSteps } from '../testing/PlainSteps';
import { Badge, Button, ConfirmDialog } from '../ui';
import { useSignedInRun } from './useSignedInRun';

const PRIORITY = {
  critical: { label: 'Very important', icon: <Disc className="h-3.5 w-3.5 fill-slate-700 text-slate-700" /> },
  high: { label: 'Important', icon: <Disc className="h-3.5 w-3.5 fill-slate-600 text-slate-600" /> },
  medium: { label: 'Medium', icon: <CircleDot className="h-3.5 w-3.5 text-slate-500" /> },
  low: { label: 'Less important', icon: <Circle className="h-3.5 w-3.5 text-slate-400" /> },
} as const;

function stepCount(test: TestCaseRecord): number {
  return test.module_type === 'backend' ? 1 : (test.structured_definition?.steps?.length ?? 0);
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

function TestRow({
  test,
  isNew,
  ticked,
  neverRuns,
  onTick,
}: {
  test: TestCaseRecord;
  isNew: boolean;
  ticked: boolean;
  /** It changes data and the site is live. */
  neverRuns: boolean;
  onTick: () => void;
}) {
  const [open, setOpen] = useState(false);
  const priority = PRIORITY[test.severity] ?? PRIORITY.medium;
  const title = plainTitle(test.title);
  return (
    <li className={isNew ? 'bg-emerald-50' : 'bg-white'}>
      <div className="flex items-center gap-3 px-4 py-2.5">
        <input type="checkbox" aria-label={title} checked={ticked} disabled={neverRuns} onChange={onTick} className="shrink-0" />
        <span title={priority.label} role="img" aria-label={priority.label} className="shrink-0">
          {priority.icon}
        </span>
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex min-w-0 flex-1 items-center gap-2 text-left">
          <span className="min-w-0 flex-1 text-sm text-slate-900">{title}</span>
          {test.is_destructive && <Badge tone="amber">{neverRuns ? 'Changes data: not on a live site' : 'Changes data'}</Badge>}
          {!isNew && test.approval_status !== 'approved' && <Badge tone="neutral">Not approved</Badge>}
          <span className="hidden whitespace-nowrap text-xs text-slate-500 sm:inline">{plural(stepCount(test), test.module_type === 'backend' ? 'request' : 'step')}</span>
          {open ? <ChevronDown className="h-4 w-4 shrink-0 text-slate-500" /> : <ChevronRight className="h-4 w-4 shrink-0 text-slate-500" />}
        </button>
      </div>
      {open && (
        <div className="space-y-2 px-4 pb-4 pl-11 text-sm text-slate-600">
          <p>{test.description}</p>
          <PlainSteps testCase={test} />
        </div>
      )}
    </li>
  );
}

const PlanPicture = () => (
  <span className="block w-44 rounded-xl border border-slate-200 bg-white p-3 shadow-sm" aria-hidden="true">
    {['w-3/4', 'w-1/2', 'w-2/3'].map((width) => (
      <span key={width} className="flex items-center gap-2.5 py-1.5">
        <span className="h-3.5 w-3.5 shrink-0 rounded border border-slate-300" />
        <span className={`h-1.5 rounded-full bg-slate-200 ${width}`} />
      </span>
    ))}
  </span>
);

export interface PlanPanelProps {
  /** null outside a conversation. */
  session: ChatSession | null;
  project: Project | null;
  tests: TestCaseRecord[];
  /** undefined while it is not known. */
  login?: LoginState | null;
  busy: boolean;
  onApply: (ids: number[], run: boolean, confirmDestructive: boolean) => void;
  /** Lets the agent write the first plan. */
  onPlan: () => void;
  /** Opens the list where single tests are changed and deleted. */
  onEdit?: () => void;
}

/** The tests of the project, the new ones of this conversation first. Ticking and applying is the approval. */
export function PlanPanel({ session, project, tests, login, busy, onApply, onPlan, onEdit }: PlanPanelProps) {
  const isLive = project?.environment_type === 'production';
  const neverRuns = (t: TestCaseRecord) => Boolean(isLive && t.is_destructive);
  const proposedKey = (session?.proposed_ids ?? []).join(',');
  const [ticked, setTicked] = useState<Set<number>>(new Set());
  const signedIn = useSignedInRun(project, login);
  const [confirmRun, setConfirmRun] = useState<boolean | null>(null);

  const shown = useMemo(() => tests.filter((t) => t.approval_status !== 'rejected'), [tests]);
  const proposed = useMemo(() => new Set(proposedKey ? proposedKey.split(',').map(Number) : []), [proposedKey]);

  // New tests start ticked, except those that change data: the user picks these on purpose.
  // Only once per set of new tests, so loading the list again keeps what the user has changed.
  const tickedFor = useRef('');
  useEffect(() => {
    if (tickedFor.current === proposedKey) return;
    const fresh = tests.filter((t) => proposed.has(t.id));
    if (fresh.length === 0 && proposed.size > 0) return; // not loaded yet
    tickedFor.current = proposedKey;
    setTicked(new Set(fresh.filter((t) => !t.is_destructive).map((t) => t.id)));
  }, [proposed, proposedKey, tests]);

  if (shown.length === 0) {
    const writing = session?.jobs.some((j) => j.job_type.endsWith('_generation') && (j.status === 'queued' || j.status === 'running'));
    return (
      <div>
        <p className="-mx-5 flex items-center gap-1.5 border-b border-slate-200 px-5 py-3 text-sm text-slate-600">
          {writing ? 'Being written' : 'Not written yet'}
          <span title="The plan lists every test before it runs." role="img" aria-label="The plan lists every test before it runs.">
            <Info className="h-3.5 w-3.5 text-slate-400" />
          </span>
        </p>
        <div className="flex flex-col items-center px-4 py-20 text-center">
          <PlanPicture />
          <h3 className="mt-6 text-base font-medium text-slate-900">{writing ? 'The plan is being written' : 'No test plan yet'}</h3>
          <p className="mt-1.5 max-w-sm text-sm leading-relaxed text-slate-500">
            The agent reads the app, then writes the plan here. Nothing runs until you apply it.
          </p>
          {!writing && project && (
            <Button size="sm" className="mt-5" disabled={busy} onClick={onPlan}>
              Plan the Tests
            </Button>
          )}
        </div>
      </div>
    );
  }

  const chosen = shown.filter((t) => ticked.has(t.id));
  const toApprove = chosen.some((t) => t.approval_status !== 'approved');
  const groupOf = (t: TestCaseRecord) => `${t.module_type === 'backend' ? 'API: ' : ''}${testCategoryLabel(t.category)}`;
  const sections = [
    { name: null, isNew: true, items: shown.filter((t) => proposed.has(t.id)) },
    { name: 'Already in the plan', isNew: false, items: shown.filter((t) => !proposed.has(t.id)) },
  ].filter((s) => s.items.length > 0);

  const toggle = (items: TestCaseRecord[], on: boolean) =>
    setTicked((prev) => {
      const next = new Set(prev);
      for (const t of items) {
        if (on && !neverRuns(t)) next.add(t.id);
        else next.delete(t.id);
      }
      return next;
    });
  const runLabel = `${toApprove ? 'Apply and Run' : 'Run'} ${plural(chosen.length, 'Test')}`;
  const go = (run: boolean, confirmed: boolean) => {
    const start = () => onApply(chosen.map((t) => t.id), run, confirmed);
    if (run) signedIn.run(chosen, runLabel, start);
    else start();
  };
  const apply = (run: boolean) => {
    if (chosen.some((t) => t.is_destructive)) setConfirmRun(run);
    else go(run, false);
  };
  const changing = chosen.filter((t) => t.is_destructive).length;

  return (
    <div>
      <div className="sticky top-0 z-10 -mx-5 mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-[var(--studio-paper,#fff)] px-5 py-3">
        <p className="text-sm text-slate-600">
          {plural(shown.length, 'test')} in {plural(new Set(shown.map(groupOf)).size, 'use case')}
          {proposed.size > 0 && (
            <>
              {' · '}
              <span className="font-medium text-emerald-700">+{proposed.size}</span> from this session
            </>
          )}
        </p>
        <div className="flex flex-wrap gap-2">
          {onEdit && (
            <Button size="sm" variant="secondary" icon={<Pencil className="h-3.5 w-3.5" />} onClick={onEdit}>
              Edit Tests
            </Button>
          )}
          {toApprove && (
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => apply(false)}>
              Apply Only
            </Button>
          )}
          <Button size="sm" disabled={busy || chosen.length === 0} icon={<Play className="h-3.5 w-3.5" />} onClick={() => apply(true)}>
            {runLabel}
          </Button>
        </div>
      </div>

      <div className="space-y-6">
        {sections.map((section) => (
          <div key={section.name ?? 'new'} className="space-y-5">
            {section.name && sections.length > 1 && <h3 className="border-t border-slate-200 pt-5 text-sm text-slate-500">{section.name}</h3>}
            {groupByCategory(section.items, groupOf).map((group) => {
              const possible = group.items.filter((t) => !neverRuns(t));
              const all = possible.length > 0 && possible.every((t) => ticked.has(t.id));
              return (
                <section key={group.category} aria-label={group.category}>
                  <label className="mb-2 flex items-center gap-3 px-4">
                    <input type="checkbox" checked={all} disabled={possible.length === 0} onChange={() => toggle(group.items, !all)} />
                    <span className="text-[15px] font-medium text-slate-900">{group.category}</span>
                    <span className="text-xs text-slate-500">{plural(group.items.length, 'test')}</span>
                    {section.isNew && <Badge tone="green">New</Badge>}
                  </label>
                  <ul className="divide-y divide-slate-200/70 overflow-hidden rounded-xl border border-slate-200">
                    {group.items.map((t) => (
                      <TestRow
                        key={t.id}
                        test={t}
                        isNew={section.isNew}
                        ticked={ticked.has(t.id)}
                        neverRuns={neverRuns(t)}
                        onTick={() => toggle([t], !ticked.has(t.id))}
                      />
                    ))}
                  </ul>
                </section>
              );
            })}
          </div>
        ))}
      </div>

      {signedIn.dialog}
      <ConfirmDialog
        open={confirmRun !== null}
        onClose={() => setConfirmRun(null)}
        onConfirm={() => {
          go(confirmRun ?? false, true);
          setConfirmRun(null);
        }}
        danger
        title="These tests change data"
        message={`${changing} of the ticked tests can create, change or delete data on ${project?.base_url ?? 'the website'}. Go on only if that is a test system.`}
        confirmLabel={confirmRun ? 'Approve and Run' : 'Approve'}
      />
    </div>
  );
}
