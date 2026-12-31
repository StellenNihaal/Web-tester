import { useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

export interface PopoverProps {
  width: number;
  /** Opens above the button when there is more room, for one at the bottom of the window. */
  above?: boolean;
  /** The button fills the place it is given. */
  grow?: boolean;
  trigger: (props: { 'aria-expanded': boolean; onClick: () => void }) => ReactNode;
  children: (close: () => void) => ReactNode;
}

/** Something small that opens below (or above) a button. A click elsewhere, Escape, or its button scrolling away closes it. */
export function Popover({ width, above = false, grow = false, trigger, children }: PopoverProps) {
  const [place, setPlace] = useState<{ left: number; top?: number; bottom?: number; maxHeight: number } | null>(null);
  const button = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const openedAt = useRef({ x: 0, y: 0 });
  const open = place !== null;
  useEffect(() => {
    if (!open) return;
    const isInside = (e: Event) => button.current?.contains(e.target as Node) || content.current?.contains(e.target as Node);
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !isInside(e)) setPlace(null);
    };
    // Other parts of the page may scroll by themselves. Only a button that moved leaves its menu behind.
    const follow = () => {
      const box = button.current?.getBoundingClientRect();
      if (!box || Math.abs(box.left - openedAt.current.x) > 2 || Math.abs(box.top - openedAt.current.y) > 2) setPlace(null);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    document.addEventListener('scroll', follow, true);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
      document.removeEventListener('scroll', follow, true);
    };
  }, [open]);
  const toggle = () => {
    // Next to the button, but never over the edge of the window.
    const box = button.current?.getBoundingClientRect();
    openedAt.current = { x: box?.left ?? 0, y: box?.top ?? 0 };
    const left = Math.max(8, Math.min(box?.left ?? 0, window.innerWidth - width - 8));
    const [top, bottom] = [(box?.top ?? 0) - 6, (box?.bottom ?? 0) + 6];
    setPlace(open ? null : above && top > window.innerHeight - bottom ? { left, bottom: window.innerHeight - top, maxHeight: top - 8 } : { left, top: bottom, maxHeight: window.innerHeight - bottom - 8 });
  };
  return (
    <div ref={button} className={`relative ${grow ? 'min-w-0' : 'shrink-0'}`}>
      {trigger({ 'aria-expanded': open, onClick: toggle })}
      {place &&
        // On top of the page: a table that scrolls sideways would cut it off.
        createPortal(
          <div
            ref={content}
            style={{ width, ...place }}
            className="wt-popover fixed z-40 overflow-y-auto max-w-[calc(100vw-1rem)] rounded-xl border border-slate-200 bg-white p-1.5 text-slate-700 shadow-xl"
          >
            {children(() => setPlace(null))}
          </div>,
          document.body,
        )}
    </div>
  );
}
