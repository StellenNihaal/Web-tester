import { useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

export interface PopoverProps {
  width: number;
  trigger: (props: { 'aria-expanded': boolean; onClick: () => void }) => ReactNode;
  children: (close: () => void) => ReactNode;
}

/** Something small that opens below a button. A click elsewhere, scrolling or Escape closes it. */
export function Popover({ width, trigger, children }: PopoverProps) {
  const [place, setPlace] = useState<{ left: number; top: number } | null>(null);
  const button = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const open = place !== null;
  useEffect(() => {
    if (!open) return;
    const isInside = (e: Event) => button.current?.contains(e.target as Node) || content.current?.contains(e.target as Node);
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !isInside(e)) setPlace(null);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    document.addEventListener('scroll', close, true);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
      document.removeEventListener('scroll', close, true);
    };
  }, [open]);
  const toggle = () => {
    // Below the button, but never over the edge of the window.
    const box = button.current?.getBoundingClientRect();
    setPlace(open ? null : { left: Math.max(8, Math.min(box?.left ?? 0, window.innerWidth - width - 8)), top: (box?.bottom ?? 0) + 6 });
  };
  return (
    <div ref={button} className="relative shrink-0">
      {trigger({ 'aria-expanded': open, onClick: toggle })}
      {place &&
        // On top of the page: a table that scrolls sideways would cut it off.
        createPortal(
          <div
            ref={content}
            style={{ width, ...place }}
            className="wt-popover fixed z-40 max-w-[calc(100vw-1rem)] rounded-xl border border-slate-200 bg-white p-1.5 text-slate-700 shadow-xl"
          >
            {children(() => setPlace(null))}
          </div>,
          document.body,
        )}
    </div>
  );
}
