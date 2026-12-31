import type { ReactNode } from 'react';

/** Hills behind an example, drawn here so that nothing is loaded from elsewhere. */
export function Scenery({ children }: { children: ReactNode }) {
  return (
    <div className="relative overflow-hidden rounded-xl bg-gradient-to-b from-sky-200 via-emerald-50 to-amber-100 p-5 sm:p-8">
      <svg viewBox="0 0 600 200" preserveAspectRatio="none" className="absolute inset-x-0 bottom-0 h-2/3 w-full" aria-hidden="true">
        <path d="M0 90 90 40l80 45 100-65 110 75 90-40 130 60v95H0Z" fill="#8fb8c4" opacity=".55" />
        <path d="M0 130c90-50 170-30 260-10s200 0 340-50v130H0Z" fill="#6fa58a" opacity=".6" />
        <path d="M0 165c120-30 240 5 340 0s180-30 260-20v55H0Z" fill="#3f7d63" opacity=".65" />
      </svg>
      <div className="relative">{children}</div>
    </div>
  );
}
