import { useEffect, useState } from 'react';
import { getLatestResults, type LatestResult } from '../../api/projectHomeApi';

/** The newest result of each test, by the id of the test; null until it is loaded. */
export function useLatestResults(projectId: number, changesWith: unknown) {
  const [latest, setLatest] = useState<Map<number, LatestResult> | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let left = false;
    getLatestResults(projectId)
      .then((results) => {
        if (left) return;
        setLatest(new Map(results.map((r) => [r.test_case_id, r])));
        setError(null);
      })
      .catch((err) => !left && setError(err instanceof Error ? err.message : 'The results could not be loaded.'));
    return () => {
      left = true;
    };
  }, [projectId, changesWith]);
  return { latest, error };
}
