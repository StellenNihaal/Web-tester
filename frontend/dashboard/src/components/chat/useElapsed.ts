import { useEffect, useState } from 'react';
import { secondsSince } from '../dateTime';

/** "1:07" since a moment, counting while `going`; until `end` when it is over. */
export function useElapsed(start: string | null | undefined, going: boolean, end?: string | null): string | null {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!going) return;
    const timer = window.setInterval(() => tick((n) => n + 1), 1000);
    return () => window.clearInterval(timer);
  }, [going]);
  if (!start || (!going && !end)) return null;
  const seconds = Math.max(0, Math.round(secondsSince(start) - (going || !end ? 0 : secondsSince(end))));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
