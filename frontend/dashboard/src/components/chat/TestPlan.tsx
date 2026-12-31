import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ChartNoAxesColumnIncreasing, Check, Circle, Goal as Target, Info, Loader2, X, type LucideIcon } from 'lucide-react';
import { updateTestCase } from '../../api/testCases';
import type { TestCaseRecord } from '../../api/testGeneration';
import { Button, Input, Textarea, useToast } from '../ui';
import { kindOf, type StepState } from './testActions';

const PRIORITY: Record<TestCaseRecord['severity'], { label: string; dot: string }> = {
  critical: { label: 'Critical', dot: 'bg-red-600' },
  high: { label: 'High', dot: 'bg-orange-500' },
  medium: { label: 'Medium', dot: 'bg-amber-400' },
  low: { label: 'Low', dot: 'bg-slate-400' },
};

/** What a person can change in a step. What it does (click, type, check) stays. */
const FIELDS: [string, string][] = [
  ['url', 'Address'],
  ['value', 'Text'],
  ['expected_text', 'Expected text'],
  ['expected_pattern', 'Expected address or pattern'],
  ['target_description', 'Name of the item'],
  ['selector', 'Place on the page (CSS selector)'],
];

export function StateIcon({ state }: { state: StepState }) {
  if (state === 'now') return <Loader2 className="h-4 w-4 animate-spin text-sky-700" role="img" aria-label="Running" />;
  if (state === 'passed') return <Check className="h-4 w-4 text-emerald-600" role="img" aria-label="Worked" />;
  if (state === 'failed' || state === 'error') return <X className="h-4 w-4 text-red-600" role="img" aria-label="Did not work" />;
  return <Circle className="h-4 w-4 text-slate-300" role="img" aria-label="Not done" />;
}

const Sign = ({ icon: Icon, label }: { icon: LucideIcon; label?: string }) => (
  <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-slate-100 text-slate-600">
    <Icon className="h-3.5 w-3.5" {...(label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': true })} />
  </span>
);

function Editor({ label, saving, onSave, onCancel, children }: { label: string; saving: boolean; onSave: () => void; onCancel: () => void; children: ReactNode }) {
  return (
    <form
      aria-label={label}
      onSubmit={(e) => {
        e.preventDefault();
        onSave();
      }}
      onKeyDown={(e) => e.key === 'Escape' && onCancel()}
      className="min-w-0 flex-1 space-y-2"
    >
      {children}
      <div className="flex justify-end gap-2">
        <Button type="button" size="sm" variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" size="sm" loading={saving}>
          Save
        </Button>
      </div>
    </form>
  );
}

/** A line that opens for editing when it is clicked. */
function Line({ label, disabled, onEdit, children }: { label: string; disabled: boolean; onEdit: () => void; children: ReactNode }) {
  if (disabled) return <div className="min-w-0 flex-1 text-sm text-slate-800">{children}</div>;
  return (
    <button type="button" title="Click to edit" aria-label={`Edit ${label}`} onClick={onEdit} className="-mx-1.5 min-w-0 flex-1 rounded-md px-1.5 text-left text-sm text-slate-800 hover:bg-slate-100">
      {children}
    </button>
  );
}

export interface TestPlanProps {
  test: TestCaseRecord | undefined;
  sentences: string[];
  stateOf: (step: number) => StepState;
  /** The step that runs now; it stays in view. */
  nowAt: number;
  /** While a test runs it cannot be changed. */
  locked: boolean;
  onTest: (test: TestCaseRecord) => void;
}

/** What the test is for and every step. A click on a line changes it. */
export function TestPlan({ test, sentences, stateOf, nowAt, locked, onTest }: TestPlanProps) {
  const { showToast } = useToast();
  const [editing, setEditing] = useState<'priority' | 'goal' | number | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [whole, setWhole] = useState(false);
  const isApi = test?.module_type === 'backend';
  const steps = test?.structured_definition?.steps ?? [];

  const box = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLOListElement>(null);
  useEffect(() => {
    const row = list.current?.children[nowAt - 1] as HTMLElement | undefined;
    if (row && box.current) box.current.scrollTop = row.offsetTop - box.current.clientHeight / 2;
  }, [nowAt]);

  const open = (what: 'priority' | 'goal' | number, values: Record<string, string>) => {
    setDraft(values);
    setEditing(what);
  };
  const save = async (changes: Record<string, unknown>) => {
    if (!test) return;
    setSaving(true);
    try {
      const saved = (await updateTestCase(test.id, changes)) as unknown as TestCaseRecord;
      onTest({ ...test, ...saved });
      setEditing(null);
      showToast({ title: 'Saved', message: 'The next run uses it.', variant: 'success' });
    } catch (err) {
      showToast({ title: 'Not saved', message: err instanceof Error ? err.message : 'Try again.', variant: 'error' });
    } finally {
      setSaving(false);
    }
  };
  const saveStep = (index: number) => {
    const before = steps[index];
    const moved = draft.selector !== undefined && draft.selector !== before.selector;
    // The other ways to find the item belong to the old place.
    const next = { ...before, ...draft, ...(moved ? { alternative_selectors: [] } : {}) };
    void save({ structured_definition: { ...test!.structured_definition, steps: steps.map((s, i) => (i === index ? next : s)) } });
  };
  const cancel = () => setEditing(null);
  const goal = test ? [test.description, test.expected_result && `Expected: ${test.expected_result}`].filter(Boolean).join(' ') : '';
  const long = goal.length > 180;

  return (
    <section aria-label="Test plan" className="flex min-h-0 min-w-0 flex-col border-slate-200 max-@3xl:border-b @3xl:border-r">
      <h4 className="flex h-11 shrink-0 items-center gap-2 border-b border-slate-100 px-3 text-sm font-medium text-slate-900">
        Test plan
        <span className="font-normal text-slate-500">
          {sentences.length} step{sentences.length === 1 ? '' : 's'}
        </span>
        {test && !locked && <span className="ml-auto truncate text-xs font-normal text-slate-500">Click a line to edit</span>}
      </h4>
      <div ref={box} className="relative min-h-0 flex-1 px-3 @3xl:overflow-y-auto">
        {test && (
          <>
            <div className="flex items-start gap-2.5 border-b border-slate-100 py-2.5">
              <Sign icon={ChartNoAxesColumnIncreasing} />
              {editing === 'priority' ? (
                <Editor label="Priority" saving={saving} onSave={() => void save({ severity: draft.severity })} onCancel={cancel}>
                  <select aria-label="Priority" autoFocus value={draft.severity} onChange={(e) => setDraft({ severity: e.target.value })} className="h-9 w-full rounded-lg border border-slate-200 bg-white px-2 text-sm">
                    {Object.entries(PRIORITY).map(([value, p]) => (
                      <option key={value} value={value}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                </Editor>
              ) : (
                <Line label="priority" disabled={locked} onEdit={() => open('priority', { severity: test.severity })}>
                  <span className="flex h-6 items-center gap-2.5">
                    <span className="font-medium text-slate-900">Priority</span>
                    <span className={`h-2 w-2 rounded-full ${PRIORITY[test.severity]?.dot ?? 'bg-slate-400'}`} aria-hidden="true" />
                    {PRIORITY[test.severity]?.label ?? test.severity}
                  </span>
                </Line>
              )}
            </div>
            <div className="flex items-start gap-2.5 border-b border-slate-100 py-2.5">
              <Sign icon={Target} />
              {editing === 'goal' ? (
                <Editor label="Goal" saving={saving} onSave={() => void save(draft)} onCancel={cancel}>
                  <Textarea aria-label="Goal" autoFocus rows={5} value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
                  <label className="block text-xs text-slate-500">
                    Expected result
                    <Textarea className="mt-1" rows={3} value={draft.expected_result} onChange={(e) => setDraft({ ...draft, expected_result: e.target.value })} />
                  </label>
                </Editor>
              ) : (
                <div className="min-w-0 flex-1">
                  <Line label="goal" disabled={locked} onEdit={() => open('goal', { description: test.description, expected_result: test.expected_result })}>
                    <span className="flex h-6 items-center gap-1.5 font-medium text-slate-900">
                      Goal
                      <span title="What the test must show. The AI judges the result by it."><Info className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" /></span>
                    </span>
                    <span className={`break-words text-slate-600 ${long && !whole ? 'line-clamp-4' : 'block'}`}>{goal}</span>
                  </Line>
                  {long && (
                    <button type="button" onClick={() => setWhole(!whole)} className="mt-1 text-sm text-slate-600 underline underline-offset-2 hover:text-slate-900">
                      {whole ? 'Show less' : 'Show more'}
                    </button>
                  )}
                </div>
              )}
            </div>
          </>
        )}
        <ol ref={list} aria-label="Steps" className="divide-y divide-slate-100">
          {sentences.map((sentence, i) => {
            const state = stateOf(i + 1);
            const { icon, label } = isApi ? { icon: Circle, label: 'Step' } : kindOf(steps[i]?.action);
            const fields = isApi ? [] : FIELDS.filter(([key]) => typeof steps[i]?.[key] === 'string');
            return (
              <li key={i} aria-current={state === 'now' ? 'step' : undefined} className={`flex items-start gap-2.5 py-2.5 ${state === 'now' ? '-mx-3 bg-sky-50 px-3 font-medium' : ''} ${state === 'failed' || state === 'error' ? '-mx-3 bg-red-50 px-3' : ''}`}>
                <Sign icon={icon} label={label} />
                {editing === i ? (
                  <Editor label={`Step ${i + 1}`} saving={saving} onSave={() => saveStep(i)} onCancel={cancel}>
                    {fields.map(([key, name], n) => (
                      <label key={key} className="block text-xs text-slate-500">
                        {name}
                        <Input className="mt-1" autoFocus={n === 0} value={draft[key] ?? ''} onChange={(e) => setDraft({ ...draft, [key]: e.target.value })} />
                      </label>
                    ))}
                  </Editor>
                ) : (
                  <>
                    <Line label={`step ${i + 1}`} disabled={locked || fields.length === 0} onEdit={() => open(i, Object.fromEntries(fields.map(([key]) => [key, String(steps[i][key])])))}>
                      <span className="block break-words pt-0.5">{sentence}</span>
                    </Line>
                    <span className="mt-1 shrink-0">
                      <StateIcon state={state} />
                    </span>
                  </>
                )}
              </li>
            );
          })}
        </ol>
      </div>
    </section>
  );
}
