import { Check, Circle, CircleDashed, Loader2, Minus, SkipForward, X, type LucideIcon } from 'lucide-react';
import type { LatestResult } from '../../api/projectHomeApi';
import type { TestCaseRecord } from '../../api/testGeneration';

export type TestState = 'planned' | 'generated' | 'running' | 'passed' | 'failed' | 'blocked' | 'skipped';

export const STATES: Record<TestState, { label: string; hint: string; icon: LucideIcon; chip: string; bar: string }> = {
  planned: { label: 'Planned', hint: 'Written, but not approved yet', icon: CircleDashed, chip: 'bg-slate-100 text-slate-700', bar: 'bg-slate-200' },
  generated: { label: 'Generated', hint: 'Approved and ready, but not run yet', icon: Circle, chip: 'bg-slate-100 text-slate-700', bar: 'bg-slate-300' },
  running: { label: 'Running', hint: 'Running or waiting for its turn', icon: Loader2, chip: 'bg-sky-100 text-sky-900', bar: 'bg-sky-400' },
  passed: { label: 'Passed', hint: 'Passed the last time', icon: Check, chip: 'bg-emerald-200 text-emerald-950', bar: 'bg-emerald-500' },
  failed: { label: 'Failed', hint: 'Failed the last time', icon: X, chip: 'bg-red-200 text-red-950', bar: 'bg-red-500' },
  blocked: { label: 'Blocked', hint: 'Something got in the way the last time', icon: Minus, chip: 'bg-amber-200 text-amber-950', bar: 'bg-amber-400' },
  skipped: { label: 'Skipped', hint: 'Left out the last time', icon: SkipForward, chip: 'bg-slate-100 text-slate-700', bar: 'bg-slate-300' },
};

export function stateOf(test: TestCaseRecord, last: LatestResult | undefined, running: boolean): TestState {
  if (running) return 'running';
  if (last) return last.status === 'error' ? 'blocked' : last.status;
  return test.approval_status === 'approved' ? 'generated' : 'planned';
}

export function StateBadge({ state, text }: { state: TestState; text?: string }) {
  const { label, hint, icon: Icon, chip } = STATES[state];
  return (
    <span title={hint} className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-0.5 text-xs font-medium ${chip}`}>
      <Icon className={`h-3 w-3 ${state === 'running' ? 'animate-spin' : ''}`} aria-hidden="true" />
      {text ?? label}
    </span>
  );
}

const ORDER: TestState[] = ['passed', 'failed', 'blocked', 'running', 'skipped', 'generated', 'planned'];

/** How a group of tests stands, as one bar. */
export function StateBar({ states, className = 'w-20' }: { states: TestState[]; className?: string }) {
  const parts = ORDER.map((state) => ({ state, n: states.filter((s) => s === state).length })).filter((p) => p.n > 0);
  const words = parts.map((p) => `${p.n} ${STATES[p.state].label.toLowerCase()}`).join(', ');
  return (
    <span role="img" aria-label={words} title={words} className={`flex h-1.5 shrink-0 gap-0.5 overflow-hidden rounded-full ${className}`}>
      {parts.map((p) => (
        <span key={p.state} className={STATES[p.state].bar} style={{ flexGrow: p.n }} />
      ))}
    </span>
  );
}
