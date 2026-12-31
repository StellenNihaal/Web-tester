import { useCallback, useState, type CSSProperties } from 'react';

const KEY = 'wt_chat_width';
export const NARROWEST = 20;
export const WIDEST = 75;

function saved(): number | null {
  try {
    const value = Number(window.localStorage.getItem(KEY));
    return value >= NARROWEST && value <= WIDEST ? value : null;
  } catch {
    return null; // Storage can be blocked; then the usual width is used.
  }
}

/** The width of the conversation in percent of the page, as the user has set it. null is the usual width. */
export function useChatWidth() {
  const [percent, setPercent] = useState<number | null>(saved);
  const change = useCallback((next: number | null) => {
    const value = next === null ? null : Math.round(Math.min(WIDEST, Math.max(NARROWEST, next)) * 10) / 10;
    setPercent(value);
    try {
      if (value === null) window.localStorage.removeItem(KEY);
      else window.localStorage.setItem(KEY, String(value));
    } catch {
      // It holds until the page is loaded again.
    }
  }, []);
  // Neither side becomes too narrow to use, also when the window gets smaller.
  const style = { '--chat-width': percent === null ? 'min(42%, 36rem)' : `clamp(20rem, ${percent}%, calc(100% - 24rem))` } as CSSProperties;
  return { percent, change, style };
}
