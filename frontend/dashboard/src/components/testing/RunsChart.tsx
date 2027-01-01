import { useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import type { TestRunRecord } from '../../api/executions';
import { formatDateTime } from '../dateTime';
import { placeAddress } from '../chat/places';

// Checked for colour-blind readers; every colour also has a name in the legend, the tooltip and the table.
const PARTS = [
  { key: 'passed_tests', label: 'Passed', color: '#10b981' },
  { key: 'failed_tests', label: 'Failed', color: '#e11d48' },
  { key: 'error_tests', label: 'Blocked', color: '#d97706' },
] as const;

/** How many tests passed in each run, oldest first; also as a table. */
export function RunsChart({ runs: newestFirst }: { runs: TestRunRecord[] }) {
  const { pathname } = useLocation();
  const runs = [...newestFirst].reverse();
  const [hovered, setHovered] = useState<number | null>(null);
  const most = Math.max(1, ...runs.map((r) => r.total_tests));
  const run = runs.find((r) => r.id === hovered) ?? null;
  return (
    <div>
      <ul className="mb-4 flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-600">
        {PARTS.map((p) => (
          <li key={p.key} className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm" style={{ background: p.color }} aria-hidden="true" />
            {p.label}
          </li>
        ))}
      </ul>
      <div className="flex gap-3">
        <div className="flex h-44 flex-col justify-between text-right text-xs tabular-nums text-slate-500" aria-hidden="true">
          <span>{most}</span>
          <span>0</span>
        </div>
        <div className="relative flex h-44 min-w-0 flex-1 items-end border-b border-t border-slate-200" onMouseLeave={() => setHovered(null)}>
          {runs.map((r) => (
            // The whole column answers to the mouse, not only the thin bar.
            <Link
              key={r.id}
              to={placeAddress(r.project_id, 'runs', { run: r.id }, pathname)}
              aria-label={`Run ${r.id}: ${r.passed_tests} passed, ${r.failed_tests} failed, ${r.error_tests} blocked`}
              onMouseEnter={() => setHovered(r.id)}
              onFocus={() => setHovered(r.id)}
              onBlur={() => setHovered(null)}
              className={`flex h-full min-w-0 max-w-16 flex-1 items-end justify-center ${r.id === hovered ? 'bg-slate-100' : ''}`}
            >
              <span className="flex w-3/5 max-w-6 flex-col-reverse gap-0.5" style={{ height: `${(r.total_tests / most) * 100}%` }}>
                {PARTS.filter((p) => r[p.key] > 0).map((p, i, shown) => (
                  <span
                    key={p.key}
                    className={i === shown.length - 1 ? 'rounded-t' : ''}
                    style={{ background: p.color, flexGrow: r[p.key], flexBasis: 0, minHeight: 2 }}
                  />
                ))}
              </span>
            </Link>
          ))}
          {run && (
            <div className="wt-popover pointer-events-none absolute right-2 top-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 shadow-lg" role="status">
              <p className="font-medium text-slate-900">
                {run.module_type === 'backend' ? 'API' : 'Website'} run #{run.id}
              </p>
              <p className="text-slate-500">{formatDateTime(run.created_at)}</p>
              {PARTS.map((p) => (
                <p key={p.key} className="mt-0.5 flex items-center gap-1.5 tabular-nums">
                  <span className="h-2 w-2 rounded-sm" style={{ background: p.color }} aria-hidden="true" />
                  {run[p.key]} {p.label.toLowerCase()}
                </p>
              ))}
            </div>
          )}
        </div>
      </div>
      <p className="mt-2 pl-8 text-xs text-slate-500">Oldest on the left, newest on the right</p>
              <details className="mt-4 text-xs text-slate-600">
                <summary className="cursor-pointer hover:text-slate-900">Show as a table</summary>
                <table className="mt-2 w-full max-w-xl text-left tabular-nums">
                  <thead>
                    <tr className="text-slate-500">
                      <th className="py-1 font-medium">Run</th>
                      <th className="font-medium">Started</th>
                      {PARTS.map((p) => (
                        <th key={p.key} className="font-medium">{p.label}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {newestFirst.map((r) => (
                      <tr key={r.id} className="border-t border-slate-100">
                        <td className="py-1">#{r.id}</td>
                        <td>{formatDateTime(r.created_at)}</td>
                        {PARTS.map((p) => (
                          <td key={p.key}>{r[p.key]}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
    </div>
  );
}
