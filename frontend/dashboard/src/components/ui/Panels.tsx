import { useId, useState, type ReactNode } from 'react';
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Info, Loader2, XCircle } from 'lucide-react';
import { Button } from './Button';
import { Card } from './Card';

export type NoticeTone = 'error' | 'warning' | 'info' | 'success';

const NOTICE: Record<NoticeTone, { box: string; icon: ReactNode }> = {
  error: {
    box: 'border-red-200 bg-red-50 text-red-800',
    icon: <XCircle className="h-4 w-4 text-red-600" />,
  },
  warning: {
    box: 'border-amber-200 bg-amber-50 text-amber-900',
    icon: <AlertTriangle className="h-4 w-4 text-amber-600" />,
  },
  info: {
    box: 'border-blue-200 bg-blue-50 text-blue-900',
    icon: <Info className="h-4 w-4 text-blue-600" />,
  },
  success: {
    box: 'border-emerald-200 bg-emerald-50 text-emerald-900',
    icon: <CheckCircle2 className="h-4 w-4 text-emerald-600" />,
  },
};

/** A message above or inside the content. Errors are read out by screen readers at once. */
export function Notice({
  tone = 'info',
  children,
  className = '',
}: {
  tone?: NoticeTone;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      role={tone === 'error' ? 'alert' : undefined}
      className={`flex items-start gap-2.5 rounded-lg border px-3.5 py-2.5 text-sm ${NOTICE[tone].box} ${className}`}
    >
      <span className="mt-0.5 shrink-0">{NOTICE[tone].icon}</span>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

export interface JobProgressProps {
  label: string;
  percent: number;
  step?: string | null;
  onCancel?: () => void;
  action?: ReactNode;
  className?: string;
}

/** What a background job is doing right now. */
export function JobProgress({ label, percent, step, onCancel, action, className = '' }: JobProgressProps) {
  return (
    <div className={`rounded-lg border border-blue-200 bg-blue-50 px-4 py-3 text-xs ${className}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-2 text-sm font-semibold text-blue-900">
          <Loader2 className="h-4 w-4 animate-spin text-blue-600" />
          <span>{label}</span>
        </span>
        <span className="flex items-center gap-2">
          <span className="font-semibold tabular-nums text-blue-900">{percent}%</span>
          {action}
          {onCancel && (
            <Button variant="secondary" size="sm" onClick={onCancel}>
              Cancel
            </Button>
          )}
        </span>
      </div>
      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-blue-100">
        <div className="h-full rounded-full bg-blue-600 transition-all" style={{ width: `${percent}%` }} />
      </div>
      <p className="mt-1.5 text-blue-800">{step || 'Working...'}</p>
    </div>
  );
}

export interface CollapsibleCardProps {
  title: string;
  /** Shown next to the title, also while closed. */
  summary?: ReactNode;
  icon?: ReactNode;
  open: boolean;
  onToggle: (open: boolean) => void;
  children: ReactNode;
  className?: string;
}

/** A card that can be closed. What is typed inside stays there while it is closed. */
export function CollapsibleCard({
  title,
  summary,
  icon,
  open,
  onToggle,
  children,
  className = '',
}: CollapsibleCardProps) {
  const contentId = useId();
  return (
    <Card className={className}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={contentId}
        onClick={() => onToggle(!open)}
        className={`flex w-full items-center gap-3 px-5 py-3.5 text-left transition-colors hover:bg-slate-50 ${
          open ? 'rounded-t-xl border-b border-slate-100' : 'rounded-xl'
        }`}
      >
        {icon && (
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
            {icon}
          </span>
        )}
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-semibold text-slate-900">{title}</span>
          {summary && <span className="mt-0.5 block text-xs text-slate-500">{summary}</span>}
        </span>
        <ChevronDown
          className={`h-4 w-4 shrink-0 text-slate-400 transition-transform ${open ? 'rotate-180' : ''}`}
        />
      </button>
      <div id={contentId} hidden={!open}>
        <div className="px-5 py-4">{children}</div>
      </div>
    </Card>
  );
}

export interface ResultBarProps {
  passed: number;
  failed: number;
  blocked: number;
  /** Tests that did not finish are the grey rest of the bar. */
  total?: number;
}

/** The result of a run in one line: a small bar and the numbers in words. */
export function ResultBar({ passed, failed, blocked, total }: ResultBarProps) {
  const all = Math.max(1, total ?? 0, passed + failed + blocked);
  const parts = [
    { label: 'passed', value: passed, bar: 'bg-emerald-500', text: 'text-emerald-700', always: true },
    { label: 'failed', value: failed, bar: 'bg-red-500', text: 'text-red-700', always: true },
    { label: 'blocked', value: blocked, bar: 'bg-amber-400', text: 'text-amber-700', always: false },
  ];
  return (
    <div className="min-w-40">
      <div className="flex h-1.5 w-full gap-px overflow-hidden rounded-full bg-slate-200" aria-hidden="true">
        {parts.map(
          (p) =>
            p.value > 0 && (
              <div key={p.label} className={p.bar} style={{ width: `${(p.value / all) * 100}%` }} />
            ),
        )}
      </div>
      <div className="mt-1.5 flex gap-3 whitespace-nowrap text-xs font-medium tabular-nums">
        {parts.map(
          (p) =>
            (p.always || p.value > 0) && (
              <span key={p.label} className={p.value > 0 ? p.text : 'text-slate-400'}>
                {p.value} {p.label}
              </span>
            ),
        )}
      </div>
    </div>
  );
}

export interface ChoiceTabsProps<T extends string> {
  label: string;
  value: T;
  options: { value: T; label: string; icon?: ReactNode }[];
  onChange: (value: T) => void;
}

/** A small switch between a few views of the same card. */
export function ChoiceTabs<T extends string>({ label, value, options, onChange }: ChoiceTabsProps<T>) {
  return (
    <div
      role="group"
      aria-label={label}
      className="wt-segmented inline-flex max-w-full flex-wrap gap-1 rounded-lg bg-slate-100 p-1"
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={o.value === value}
          onClick={() => onChange(o.value)}
          className={`wt-segment inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
            o.value === value
              ? 'wt-segment-active bg-white text-blue-700 shadow-sm'
              : 'text-slate-600 hover:text-slate-900'
          }`}
        >
          {o.icon}
          {o.label}
        </button>
      ))}
    </div>
  );
}

export interface GroupSectionProps {
  label: string;
  count: number;
  defaultOpen?: boolean;
  children: ReactNode;
}

/** One group of a long list, which can be folded away. */
export function GroupSection({ label, count, defaultOpen = true, children }: GroupSectionProps) {
  const [open, setOpen] = useState(defaultOpen);
  const contentId = useId();
  return (
    <div role="group" aria-label={label} className="wt-card rounded-xl border border-slate-200 bg-white">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={contentId}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-2 rounded-xl px-4 py-2.5 text-left text-sm hover:bg-slate-50"
      >
        <ChevronRight
          className={`h-4 w-4 text-slate-400 transition-transform ${open ? 'rotate-90' : ''}`}
        />
        <span className="font-semibold text-slate-800">{label}</span>
        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs tabular-nums text-slate-600">{count}</span>
      </button>
      <div id={contentId} hidden={!open} className="border-t border-slate-100">
        {children}
      </div>
    </div>
  );
}

/** Settings most people never need, behind one click. */
export function MoreOptions({ label, children }: { label: string; children: ReactNode }) {
  return (
    <details className="group rounded-lg border border-slate-200 bg-slate-50/60">
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded-lg px-3.5 py-2.5 text-xs font-medium text-slate-600 hover:text-slate-900 [&::-webkit-details-marker]:hidden">
        <ChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" />
        {label}
      </summary>
      <div className="px-3.5 pb-4 pt-1">{children}</div>
    </details>
  );
}

export interface StatStripItem {
  label: string;
  value: ReactNode;
  tone?: 'neutral' | 'green' | 'red' | 'amber';
  hint?: string;
}

const STAT_TONE = {
  neutral: 'text-slate-900',
  green: 'text-emerald-700',
  red: 'text-red-700',
  amber: 'text-amber-700',
};

/** A few numbers side by side in one low card, so that the list below stays in sight. */
export function StatStrip({ items }: { items: StatStripItem[] }) {
  return (
    <Card>
      <dl className="flex flex-wrap gap-x-10 gap-y-3 px-5 py-3.5">
        {items.map((item) => (
          <div key={item.label}>
            <dt className="text-xs text-slate-500">{item.label}</dt>
            <dd className={`text-xl font-semibold tabular-nums ${STAT_TONE[item.value === 0 ? 'neutral' : (item.tone ?? 'neutral')]}`}>
              {item.value}
              {item.hint && <span className="ml-2 text-xs font-normal text-slate-500">{item.hint}</span>}
            </dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}
