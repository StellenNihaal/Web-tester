import type { ReactNode } from 'react';

/** A suggestion with a small picture. `action` says what a click does. */
export function StartCard({
  title,
  hint,
  action,
  picture,
  progress,
  narrow = false,
  onClick,
}: {
  title: string;
  hint: string;
  action: string;
  picture: ReactNode;
  /** 0 to 1, as a small bar beside the hint. */
  progress?: number;
  /** In a row that scrolls sideways. */
  narrow?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`wt-card group flex flex-col rounded-2xl border border-slate-200 bg-white p-2 text-left transition-shadow hover:shadow-md ${narrow ? 'w-52 shrink-0 snap-start' : ''}`}
    >
      <span className="relative block h-28 w-full overflow-hidden rounded-xl bg-slate-100 p-3 text-xs text-slate-500" aria-hidden="true">
        {picture}
        <span className="absolute bottom-2.5 right-2.5 rounded-lg bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-white group-hover:bg-slate-700">
          {action}
        </span>
      </span>
      <span className="px-2 pt-3 text-[15px] font-medium text-slate-900">{title}</span>
      <span className="flex w-full items-center gap-2 px-2 pb-2 pt-1 text-xs text-slate-500">
        {hint}
        {progress !== undefined && (
          <span className="h-1 flex-1 overflow-hidden rounded-full bg-slate-200" aria-hidden="true">
            <span className="block h-full rounded-full bg-emerald-600" style={{ width: `${Math.round(progress * 100)}%` }} />
          </span>
        )}
      </span>
    </button>
  );
}

export const Paper = ({ children }: { children: ReactNode }) => (
  <span className="block h-full w-full space-y-1.5 rounded-lg bg-white p-2.5 shadow-sm">{children}</span>
);
export const Line = ({ width }: { width: string }) => <span className={`block h-1.5 rounded-full bg-slate-200 ${width}`} />;
