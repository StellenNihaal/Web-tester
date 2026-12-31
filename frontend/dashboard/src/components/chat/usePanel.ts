import { useCallback, useState } from 'react';
import type { DetailsTab } from './DetailsPanel';

interface Place {
  tab: DetailsTab;
  /** The run that is open in Test Runs, or that the open test belongs to. */
  runId: number | null;
  /** The test that is open. */
  testId: number | null;
}

const KEPT = 50;

/** What the side panel shows, and what it showed before, for its back and forward arrows. */
export function usePanel() {
  const [{ places, at }, setHistory] = useState<{ places: Place[]; at: number }>({ places: [{ tab: 'setup', runId: null, testId: null }], at: 0 });

  const go = useCallback((tab: DetailsTab, runId: number | null = null, testId: number | null = null) => {
    setHistory((prev) => {
      const now = prev.places[prev.at];
      // A click on the tab of a test shows the test that was open there.
      const last = tab === 'test' && testId === null ? [...prev.places].reverse().find((p) => p.tab === 'test') : undefined;
      const next: Place = last ?? { tab, runId, testId };
      if (now.tab === next.tab && now.runId === next.runId && now.testId === next.testId) return prev;
      const kept = [...prev.places.slice(0, prev.at + 1), next].slice(-KEPT);
      return { places: kept, at: kept.length - 1 };
    });
  }, []);
  const move = (by: number) => setHistory((prev) => ({ ...prev, at: Math.min(prev.places.length - 1, Math.max(0, prev.at + by)) }));

  return {
    ...places[at],
    /** The test in the tab for tests, also while another tab is in view. */
    lastTestId: [...places].reverse().find((p) => p.tab === 'test')?.testId ?? null,
    go,
    back: at > 0 ? () => move(-1) : undefined,
    forward: at < places.length - 1 ? () => move(1) : undefined,
  };
}

export type Panel = ReturnType<typeof usePanel>;
