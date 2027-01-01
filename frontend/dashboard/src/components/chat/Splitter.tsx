import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { NARROWEST, WIDEST } from './useChatWidth';

const USUAL = 42;

/** The line between the conversation and the panel. Drag it, or use the arrow keys; a double click sets the usual width. */
export function Splitter({ shown, percent, onChange }: { /** Both sides are in view. */ shown: boolean; percent: number | null; onChange: (percent: number | null) => void }) {
  const line = useRef<HTMLDivElement>(null);
  const [dragging, setDragging] = useState(false);

  const move = (e: PointerEvent) => {
    const page = line.current?.parentElement?.getBoundingClientRect();
    if (dragging && page && page.width > 0) onChange(((e.clientX - page.left) / page.width) * 100);
  };
  const onKeyDown = (e: KeyboardEvent) => {
    const by = { ArrowLeft: -2, ArrowRight: 2 }[e.key];
    if (by) {
      e.preventDefault();
      onChange((percent ?? USUAL) + by);
    }
  };
  return (
    <div
      ref={line}
      aria-hidden={!shown}
      data-dragging={dragging || undefined}
      role="separator"
      aria-label="Width of the conversation"
      aria-orientation="vertical"
      aria-valuemin={NARROWEST}
      aria-valuemax={WIDEST}
      aria-valuenow={Math.round(percent ?? USUAL)}
      tabIndex={shown ? 0 : -1}
      title="Drag to change the width. Double-click for the usual width."
      onPointerDown={(e) => {
        e.preventDefault(); // no text is marked while dragging
        e.currentTarget.setPointerCapture?.(e.pointerId);
        setDragging(true);
      }}
      onPointerMove={move}
      onPointerUp={() => setDragging(false)}
      onPointerCancel={() => setDragging(false)}
      onDoubleClick={() => onChange(null)}
      onKeyDown={onKeyDown}
      className={`group relative z-20 -mx-1.5 hidden w-3 shrink-0 cursor-col-resize touch-none justify-center focus:outline-none lg:flex ${shown ? '' : 'invisible'}`}
    >
      <span className={`h-full transition-all ${dragging ? 'w-0.5 bg-blue-600' : 'w-px bg-slate-200 group-hover:w-0.5 group-hover:bg-slate-400 group-focus-visible:w-0.5 group-focus-visible:bg-blue-600'}`} />
      <span className={`absolute top-1/2 h-9 w-1.5 -translate-y-1/2 rounded-full border border-slate-300 bg-white transition-opacity ${dragging ? 'opacity-100' : 'opacity-70 group-hover:opacity-100'}`} aria-hidden="true" />
    </div>
  );
}
