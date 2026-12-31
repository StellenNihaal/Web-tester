import { useState } from 'react';

export interface Slice {
  label: string;
  value: number;
  color: string;
}

const R = 40;
const AROUND = 2 * Math.PI * R;
const GAP = 1.5;

/** Parts of a whole. The list beside it says the same in words and numbers. */
export function Donut({ title, total, unit, slices, count }: { title: string; total: number; unit: string; slices: Slice[]; count: (n: number) => string }) {
  const [hovered, setHovered] = useState<string | null>(null);
  const all = Math.max(1, slices.reduce((n, s) => n + s.value, 0));
  let at = 0;
  return (
    <div role="group" aria-label={title} className="flex flex-wrap items-center gap-x-8 gap-y-4">
      <div className="relative h-32 w-32 shrink-0">
        <svg viewBox="0 0 100 100" className="h-full w-full -rotate-90" aria-hidden="true">
          {slices.map((s) => {
            const length = (s.value / all) * AROUND;
            const from = at;
            at += length;
            return (
              <circle
                key={s.label}
                cx="50"
                cy="50"
                r={R}
                fill="none"
                stroke={s.color}
                strokeWidth={hovered === s.label ? 16 : 13}
                strokeDasharray={`${Math.max(0.5, length - (slices.length > 1 ? GAP : 0))} ${AROUND}`}
                strokeDashoffset={-from}
                onMouseEnter={() => setHovered(s.label)}
                onMouseLeave={() => setHovered(null)}
              >
                <title>{`${s.label}: ${count(s.value)}`}</title>
              </circle>
            );
          })}
        </svg>
        <p className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-lg font-medium leading-6 text-slate-900">{total}</span>
          <span className="text-[11px] text-slate-500">{unit}</span>
        </p>
      </div>
      <ul className="min-w-48 flex-1 text-sm">
        {slices.map((s) => (
          <li
            key={s.label}
            onMouseEnter={() => setHovered(s.label)}
            onMouseLeave={() => setHovered(null)}
            className={`flex items-center gap-2.5 rounded px-1.5 py-1 ${hovered === s.label ? 'bg-slate-100' : ''}`}
          >
            <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: s.color }} aria-hidden="true" />
            <span className="min-w-0 flex-1 truncate text-slate-600">{s.label}</span>
            <span className="tabular-nums text-slate-900">{count(s.value)}</span>
            <span className="w-10 text-right text-xs tabular-nums text-slate-500">{Math.round((s.value / all) * 100)}%</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
