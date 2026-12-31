import { useEffect, useState } from 'react';

const STEP_MS = 30;
const LONGEST_MS = 1500;

/** Shows a new text word by word, never slower than 1.5 seconds. At once for people who want less motion. */
export function useTyped(text: string, wanted: boolean, onStep: () => void): string {
  const words = text.split(/(?<=\s)/);
  const [shown, setShown] = useState(() =>
    wanted && window.matchMedia && !window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : Infinity,
  );
  const total = words.length;
  const done = shown >= total;
  useEffect(() => {
    if (done) return;
    const perStep = Math.max(1, Math.ceil(total / (LONGEST_MS / STEP_MS)));
    const timer = window.setInterval(() => setShown((n) => n + perStep), STEP_MS);
    return () => window.clearInterval(timer);
  }, [done, total]);
  useEffect(() => {
    if (!done) onStep(); // what comes with the end can be tall: the caller handles that
  }, [shown, done, onStep]);
  return done ? text : words.slice(0, shown).join('');
}
