import type { ReactNode } from 'react';

function Drawing({ children }: { children: ReactNode }) {
  return (
    <svg width="124" height="84" viewBox="0 0 124 84" fill="none" strokeWidth="1.1" strokeLinejoin="round" strokeLinecap="round" className="text-slate-700" stroke="currentColor" aria-hidden="true">
      {children}
    </svg>
  );
}

const paper = 'fill-white';
const faint = 'text-slate-300';

/** A stack of sheets with ticks. */
export function SheetsDrawing() {
  return (
    <Drawing>
      <path className={`${paper} ${faint}`} stroke="currentColor" d="M8 54 66 76 118 50 60 30Z" />
      <path className={`${paper} text-slate-400`} stroke="currentColor" d="M8 46 66 68 118 42 60 22Z" />
      <path className={paper} d="M8 36 66 58 118 32 60 12Z" />
      {[0, 1, 2].map((i) => (
        <g key={i} transform={`translate(${i * 15.5} ${i * -7.6})`}>
          <path d="m27 36 4 1.5 4-2-4-1.5Z" />
          <path className="text-slate-400" stroke="currentColor" d="m39 40 25 9.5" />
        </g>
      ))}
    </Drawing>
  );
}

/** A film reel. */
export function ReelDrawing() {
  return (
    <Drawing>
      <path className={faint} stroke="currentColor" d="M20 52c4 12 21 20 42 20s38-8 42-20" />
      <path className={paper} d="M16 34v11c0 12 20 21 46 21s46-9 46-21V34" />
      <ellipse className={paper} cx="62" cy="34" rx="46" ry="21" />
      <ellipse className="text-slate-400" stroke="currentColor" cx="62" cy="34" rx="40" ry="17.5" />
      {[
        [62, 21.5], [88, 30], [78, 44], [46, 44], [36, 30],
      ].map(([x, y]) => (
        <ellipse key={x} cx={x} cy={y} rx="9" ry="4" />
      ))}
      <ellipse className={paper} cx="62" cy="34" rx="6" ry="3" />
      <path d="M58 33v-5c0-1.5 8-1.5 8 0v5" className={paper} />
      <path className={paper} d="M17 49 4 60v7l22-11" />
    </Drawing>
  );
}

/** A map with a route on it. */
export function MapDrawing() {
  return (
    <Drawing>
      <path className={faint} stroke="currentColor" d="m6 60 32 14 36-16 32 12" />
      <path className={paper} d="M6 30 38 44v24L6 54Z" />
      <path className={paper} d="M38 44 74 28v24L38 68Z" />
      <path className={paper} d="m74 28 34 13v24L74 52Z" />
      <path className="text-slate-400" stroke="currentColor" strokeDasharray="3 3" d="M15 45c10 2 12 10 22 11s16-14 28-13 12 9 24 6" />
      <circle className={paper} cx="15" cy="45" r="2.5" />
      <path className={paper} d="M92 49c-8-9-11-14-11-20a11 11 0 0 1 22 0c0 6-3 11-11 20Z" />
      <circle cx="92" cy="29" r="4" />
    </Drawing>
  );
}
