import { useEffect, useRef, type KeyboardEvent, type PointerEvent } from 'react';
import { ArrowLeft, Loader2, RotateCw } from 'lucide-react';
import type { LiveEvent, LiveLoginState } from '../../api/liveLogin';
import { BrowserFrame, LiveBadge } from './BrowserFrame';

const KEYS = new Set(['Enter', 'Tab', 'Backspace', 'Delete', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown']);
const MOVE_GAP_MS = 80;
const tool = 'rounded p-1 text-slate-600 hover:bg-slate-200 disabled:opacity-40';

/** The picture of a browser on the server. Clicks and keys go there. */
export function LiveBrowser({ live, picture, onEvent }: { live: LiveLoginState | null; picture: string | null; onEvent: (event: LiveEvent) => void }) {
  const area = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const lastMove = useRef(0);
  const usable = live?.state === 'open';

  const place = (e: { clientX: number; clientY: number }) => {
    const box = area.current?.getBoundingClientRect();
    if (!box?.width || !live) return { x: 0, y: 0 };
    const inside = (value: number, limit: number) => Math.round(Math.min(Math.max(value, 0), limit - 1));
    return {
      x: inside(((e.clientX - box.left) / box.width) * live.width, live.width),
      y: inside(((e.clientY - box.top) / box.height) * live.height, live.height),
    };
  };

  // React listens to the wheel without being able to keep the dialog from scrolling along.
  const wheel = useRef<(e: WheelEvent) => void>(() => undefined);
  useEffect(() => {
    wheel.current = (e) => {
      if (!usable) return;
      e.preventDefault();
      onEvent({ type: 'wheel', ...place(e), y_by: Math.max(-3000, Math.min(3000, e.deltaY)) });
    };
  });
  useEffect(() => {
    const element = area.current;
    const listen = (e: WheelEvent) => wheel.current(e);
    element?.addEventListener('wheel', listen, { passive: false });
    return () => element?.removeEventListener('wheel', listen);
  }, []);

  const press = (e: PointerEvent, type: 'down' | 'up') => {
    if (!usable || e.button !== 0) return;
    e.preventDefault();
    if (type === 'down') {
      area.current?.setPointerCapture?.(e.pointerId);
      field.current?.focus({ preventScroll: true });
    }
    onEvent({ type, ...place(e) });
  };
  const move = (e: PointerEvent) => {
    const now = Date.now();
    if (!usable || now - lastMove.current < MOVE_GAP_MS) return;
    lastMove.current = now;
    onEvent({ type: 'move', ...place(e) });
  };
  const key = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return;
    if (e.key === 'Escape') {
      // The way out for those who use no mouse: Tab belongs to the website.
      e.stopPropagation();
      e.nativeEvent.stopImmediatePropagation();
      field.current?.blur();
      return;
    }
    const all = (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a';
    if (!all && !KEYS.has(e.key)) return; // letters arrive as input
    e.preventDefault();
    onEvent({ type: 'key', key: all ? 'Control+A' : e.key === 'Tab' && e.shiftKey ? 'Shift+Tab' : e.key });
  };
  const typed = (value: string) => {
    if (field.current) field.current.value = '';
    for (let at = 0; at < value.length; at += 500) onEvent({ type: 'text', text: value.slice(at, at + 500) });
  };

  return (
    <BrowserFrame
      address={live?.url ?? ''}
      state={usable ? <LiveBadge /> : undefined}
      tools={
        <span className="flex">
          <button type="button" aria-label="Back" disabled={!usable} className={tool} onClick={() => onEvent({ type: 'back' })}>
            <ArrowLeft className="h-3.5 w-3.5" />
          </button>
          <button type="button" aria-label="Load again" disabled={!usable} className={tool} onClick={() => onEvent({ type: 'reload' })}>
            <RotateCw className="h-3.5 w-3.5" />
          </button>
        </span>
      }
    >
      <div
        ref={area}
        className="absolute inset-0 touch-none select-none rounded-b-xl focus-within:ring-2 focus-within:ring-inset focus-within:ring-blue-500"
        onPointerDown={(e) => press(e, 'down')}
        onPointerUp={(e) => press(e, 'up')}
        onPointerMove={move}
      >
        {picture && <img src={`data:image/jpeg;base64,${picture}`} alt="The website in the live browser" draggable={false} className="h-full w-full" />}
        <textarea
          ref={field}
          aria-label="Type into the live browser. Escape leaves it."
          disabled={!usable}
          autoComplete="off"
          autoCapitalize="off"
          autoCorrect="off"
          spellCheck={false}
          onKeyDown={key}
          onInput={(e) => {
            if (!(e.nativeEvent as InputEvent).isComposing) typed(e.currentTarget.value);
          }}
          onCompositionEnd={(e) => typed(e.currentTarget.value)}
          // Large enough letters, or a phone zooms in.
          className="pointer-events-none absolute left-0 top-0 h-px w-px resize-none border-0 p-0 text-base opacity-0"
        />
        {(!picture || live?.state === 'checking') && (
          <p role="status" className="absolute inset-0 flex items-center justify-center gap-2 bg-slate-50/90 text-sm text-slate-600">
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            {live?.state === 'checking' ? 'Checking the login in a new window' : 'Opening the browser'}
          </p>
        )}
      </div>
    </BrowserFrame>
  );
}
