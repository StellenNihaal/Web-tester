import { describe, expect, it } from 'vitest';
import type { TestResultRecord } from '../../api/executions';
import type { TestCaseRecord } from '../../api/testGeneration';
import { layout, pagesOf, pathOf, picturesOf } from './pageFlow';

const test = (steps: unknown[]) => ({ structured_definition: { start_url: 'https://shop.com/', steps } }) as unknown as TestCaseRecord;
const result = (snapshot: unknown, artifacts: unknown[] = []) => ({ response_snapshot: snapshot, artifacts }) as unknown as TestResultRecord;

describe('the pages of a run', () => {
  it('sees one page in different spellings of its address', () => {
    expect(['https://shop.com/cart?x=1', '/cart/', 'https://shop.com', ''].map(pathOf)).toEqual(['/cart', '/cart', '/', null]);
  });

  it('shows the plan first, then what was really opened', () => {
    const planned = test([{ action: 'navigate', url: '/cart' }, { action: 'click' }]);
    expect(pagesOf(planned, null)).toEqual(['/', '/cart']);
    const opened = [{ resource_type: 'document', url: 'https://shop.com/' }, { resource_type: 'image', url: '/a.png' }, { resource_type: 'document', url: 'https://shop.com/cart' }];
    expect(pagesOf(planned, result({ captured_responses: opened, final_url: 'https://shop.com/thanks' }))).toEqual(['/', '/cart', '/thanks']);
  });

  it('puts the pages from left to right and counts the tests on each way', () => {
    const flow = layout([{ key: 'a', pages: ['/', '/cart'] }, { key: 'b', pages: ['/', '/login'] }, { key: 'c', pages: ['/', '/cart'] }]);
    expect(flow.nodes.map((n) => [n.path, n.column, n.row, n.tests])).toEqual([['/', 0, 0, 3], ['/cart', 1, 0, 2], ['/login', 1, 1, 1]]);
    expect(flow.edges.find((e) => e.to === '/cart')).toEqual({ from: '/', to: '/cart', tests: ['a', 'c'] });
    expect([flow.columns, flow.rows]).toEqual([2, 2]);
    expect(layout([]).nodes).toEqual([]);
  });

  it('takes the picture of the last page from the end of the test', () => {
    const shot = { id: 8, artifact_type: 'screenshot', file_path: 'runs/1/3_final.png' };
    expect(picturesOf([result({ final_url: 'https://shop.com/thanks' }, [shot])])).toEqual(new Map([['/thanks', 8]]));
  });
});
