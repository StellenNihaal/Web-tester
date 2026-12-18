import { describe, expect, it } from 'vitest';
import { latestRunFirst } from './grouping';

describe('latestRunFirst', () => {
  it('puts the test that ran last on top', () => {
    const rows = [
      { id: 1, executed_at: '2026-12-17T18:46:33Z' },
      { id: 2, executed_at: '2026-12-18T11:02:37Z' },
      { id: 3, executed_at: null },
      { id: 4, executed_at: '2026-12-17T18:46:33Z' },
    ];
    expect(latestRunFirst(rows).map((r) => r.id)).toEqual([2, 4, 1, 3]);
    expect(rows.map((r) => r.id)).toEqual([1, 2, 3, 4]); // the original list is left as it was
  });
});
