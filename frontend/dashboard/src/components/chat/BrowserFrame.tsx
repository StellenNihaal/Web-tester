import type { ReactNode } from 'react';

/** Looks like the window of a browser, around a picture of one. */
export function BrowserFrame({ address, state, tools, footer, children }: { address: string; state?: ReactNode; tools?: ReactNode; footer?: ReactNode; children: ReactNode }) {
  return (
    <div className="wt-card overflow-hidden rounded-xl border border-slate-200 bg-white">
      <div className="flex items-center gap-3 border-b border-slate-200 bg-slate-100 px-3.5 py-2">
        <span className="flex gap-1.5" aria-hidden="true">
          {[0, 1, 2].map((n) => (
            <span key={n} className="h-2.5 w-2.5 rounded-full bg-slate-300" />
          ))}
        </span>
        {tools}
        <span className="min-w-0 flex-1 truncate rounded-md bg-white px-2.5 py-1 text-xs text-slate-600" title={address}>
          {address || ' '}
        </span>
        {state && <span className="shrink-0 text-xs text-slate-500">{state}</span>}
      </div>
      <div className="relative aspect-[16/10] bg-slate-50">{children}</div>
      {footer && <div className="border-t border-slate-200 px-4 py-2.5 text-sm text-slate-600">{footer}</div>}
    </div>
  );
}

export function LiveBadge() {
  return (
    <span className="inline-flex items-center gap-1.5 rounded bg-red-600 px-1.5 py-0.5 text-[11px] font-semibold text-white">
      <span className="h-1.5 w-1.5 rounded-full bg-white motion-safe:animate-pulse" aria-hidden="true" />
      LIVE
    </span>
  );
}
