import { useCallback, useState } from 'react';
import type { DetailsTab } from './DetailsPanel';

export interface Place {
  tab: DetailsTab;
  /** The run that is open in Test Runs, that the open test belongs to, or whose report is open. */
  runId: number | null;
  /** The test that is open. */
  testId: number | null;
  /** The bug that is open in Bugs. */
  bugId: number | null;
}

const KEPT = 50;
/** These show one record. A click on their tab shows the one that was open there. */
const OF_ONE = ['test', 'case', 'report'];
const START: Place = { tab: 'setup', runId: null, testId: null, bugId: null };

/** What the side panel shows, and what it showed before, for its back and forward arrows. */
export function usePanel() {
  const [{ places, at }, setHistory] = useState<{ places: Place[]; at: number }>({ places: [START], at: 0 });

  const go = useCallback((tab: DetailsTab, runId: number | null = null, testId: number | null = null, bugId: number | null = null) => {
    setHistory((prev) => {
      const now = prev.places[prev.at];
      const last = OF_ONE.includes(tab) && runId === null && testId === null ? [...prev.places].reverse().find((p) => p.tab === tab) : undefined;
      const next: Place = last ?? { tab, runId, testId, bugId };
      if (now.tab === next.tab && now.runId === next.runId && now.testId === next.testId && now.bugId === next.bugId) return prev;
      const kept = [...prev.places.slice(0, prev.at + 1), next].slice(-KEPT);
      return { places: kept, at: kept.length - 1 };
    });
  }, []);
  const move = (by: number) => setHistory((prev) => ({ ...prev, at: Math.min(prev.places.length - 1, Math.max(0, prev.at + by)) }));

  return {
    ...places[at],
    /** What a tab showed last, also while another tab is in view. */
    last: (tab: DetailsTab): Place | null => [...places].reverse().find((p) => p.tab === tab) ?? null,
    go,
    back: at > 0 ? () => move(-1) : undefined,
    forward: at < places.length - 1 ? () => move(1) : undefined,
  };
}

export type Panel = ReturnType<typeof usePanel>;
