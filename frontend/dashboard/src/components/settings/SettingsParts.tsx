import type { ReactNode } from 'react';

/** A settings tab. Its name is in the tab already, so here only screen readers get it. */
export function SettingsPage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="relative space-y-6">
      <h2 className="sr-only">{title}</h2>
      {children}
    </div>
  );
}

const CARD = 'wt-card rounded-xl border border-slate-200 bg-white';

/** Rows with a line between them. */
export function SettingsBox({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section aria-label={label} className={`${CARD} divide-y divide-slate-100 px-5`}>
      {children}
    </section>
  );
}

/** What it is on the left, the control on the right. */
export function SettingsRow({ title, text, children }: { title: string; text?: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 py-4">
      <div className="min-w-0 flex-1 basis-56">
        <h3 className="text-sm font-medium text-slate-900">{title}</h3>
        {text && <p className="mt-0.5 text-xs leading-relaxed text-slate-500">{text}</p>}
      </div>
      {children}
    </div>
  );
}

export function SettingsCard({ title, text, action, children }: { title: string; text?: ReactNode; action?: ReactNode; children?: ReactNode }) {
  return (
    <section aria-label={title} className={`${CARD} p-5`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-64">
          <h3 className="text-sm font-medium text-slate-900">{title}</h3>
          {text && <p className="mt-0.5 text-xs leading-relaxed text-slate-500">{text}</p>}
        </div>
        {action}
      </div>
      {children && <div className="mt-4">{children}</div>}
    </section>
  );
}

export function Switch({ label, checked, disabled, onChange }: { label: string; checked: boolean; disabled?: boolean; onChange: (on: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-label={label}
      aria-checked={checked}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-50 ${checked ? 'bg-emerald-600' : 'bg-slate-300'}`}
    >
      <span className={`absolute left-0.5 top-0.5 h-4 w-4 rounded-full bg-white shadow transition-transform ${checked ? 'translate-x-4' : ''}`} aria-hidden="true" />
    </button>
  );
}
