import type { ReactNode } from 'react';
import { ArrowDown, ArrowUp, Funnel, Search } from 'lucide-react';
import { Button, Input, Select } from '../ui';
import { Popover } from './Popover';

export function SearchField({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <div className="relative w-44 max-sm:flex-1">
      <Input aria-label={label} placeholder={label} value={value} onChange={(e) => onChange(e.target.value)} className="pl-9" />
      <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" aria-hidden="true" />
    </div>
  );
}

export interface Filter {
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** The first one shows everything and has the value ''. */
  options: { value: string; label: string }[];
}

export function FilterButton({ filters }: { filters: Filter[] }) {
  const active = filters.filter((f) => f.value).length;
  return (
    <Popover
      width={240}
      trigger={(props) => (
        <button
          type="button"
          aria-label={active ? `Filter, ${active} active` : 'Filter'}
          title="Filter"
          className={`relative flex h-9 w-9 items-center justify-center rounded-lg border bg-white hover:bg-slate-50 ${active ? 'border-slate-500 text-slate-900' : 'border-slate-200 text-slate-600'}`}
          {...props}
        >
          <Funnel className="h-4 w-4" />
          {active > 0 && <span className="absolute -right-1 -top-1 h-2.5 w-2.5 rounded-full bg-emerald-500" aria-hidden="true" />}
        </button>
      )}
    >
      {() => (
        <div className="space-y-3 p-2">
          {filters.map((f) => (
            <Select key={f.label} label={f.label} value={f.value} options={f.options} onChange={(e) => f.onChange(e.target.value)} />
          ))}
          <Button size="sm" variant="ghost" disabled={active === 0} onClick={() => filters.forEach((f) => f.onChange(''))}>
            Clear Filters
          </Button>
        </div>
      )}
    </Popover>
  );
}

export const Separator = () => <span className="h-5 w-px bg-slate-200" aria-hidden="true" />;

/** The name of a column that sorts the table. */
export function SortHeader({ children, up, onToggle }: { children: ReactNode; up: boolean; onToggle: () => void }) {
  const Arrow = up ? ArrowUp : ArrowDown;
  return (
    <button type="button" onClick={onToggle} className="flex items-center gap-1 hover:text-slate-900">
      {children}
      <Arrow className="h-3.5 w-3.5" aria-hidden="true" />
    </button>
  );
}

/** Drawing, title, text and what to do about it, in the middle of an empty list. */
export function EmptyList({ drawing, title, text, action }: { drawing: ReactNode; title: string; text: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center px-4 pb-10 pt-20 text-center">
      {drawing}
      <h3 className="mt-5 text-sm font-medium text-slate-900">{title}</h3>
      <p className="mt-1.5 max-w-xs text-sm leading-relaxed text-slate-500">{text}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
