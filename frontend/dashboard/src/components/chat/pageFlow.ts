import type { TestResultRecord } from '../../api/executions';
import type { TestCaseRecord } from '../../api/testGeneration';

/** "https://shop.com/cart?x=1" and "/cart/" are the same page. */
export function pathOf(url: unknown): string | null {
  if (typeof url !== 'string' || !url.trim()) return null;
  try {
    const path = new URL(url, 'http://site').pathname.replace(/\/+$/, '');
    return path || '/';
  } catch {
    return null;
  }
}

type Row = Record<string, unknown>;
const rows = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((v): v is Row => Boolean(v) && typeof v === 'object') : []);
const inOrder = (paths: (string | null)[]) => paths.filter((p, i): p is string => p !== null && p !== paths[i - 1]);

/** The pages a test goes through: those it really opened, and before that those in its plan. */
export function pagesOf(test: TestCaseRecord | undefined, result: TestResultRecord | null): string[] {
  const definition = test?.structured_definition;
  const planned = inOrder([pathOf(definition?.start_url), ...(definition?.steps ?? []).map((s) => (s.action === 'navigate' ? pathOf(s.url ?? s.target) : null))]);
  const snapshot = result?.response_snapshot;
  const opened = inOrder([
    ...rows(snapshot?.captured_responses).map((r) => (r.resource_type === 'document' ? pathOf(r.url) : null)),
    pathOf(snapshot?.final_url),
  ].filter((p) => p !== null));
  return opened.length >= planned.length ? opened : planned;
}

/** A picture of each page, from the evidence of the results: the evidence id by path. */
export function picturesOf(results: TestResultRecord[]): Map<string, number> {
  const found = new Map<string, number>();
  for (const result of results) {
    const named = (label: unknown) => result.artifacts?.find((a) => a.artifact_type === 'screenshot' && a.file_path.endsWith(`_${String(label)}.png`))?.id;
    for (const step of rows(result.response_snapshot?.step_results)) {
      const path = step.action === 'navigate' ? pathOf(step.target) : null;
      const picture = step.screenshot ? named(step.screenshot) : undefined;
      if (path && picture && !found.has(path)) found.set(path, picture);
    }
    const last = pathOf(result.response_snapshot?.final_url);
    const picture = named('final') ?? named('failure');
    if (last && picture && !found.has(last)) found.set(last, picture);
  }
  return found;
}

export interface FlowNode {
  path: string;
  column: number;
  row: number;
  tests: number;
}

export interface Flow {
  nodes: FlowNode[];
  /** `from` is null for the start. */
  edges: { from: string | null; to: string; tests: string[] }[];
  columns: number;
  rows: number;
}

/** Pages from left to right in the order the tests reach them. */
export function layout(paths: { key: string; pages: string[] }[]): Flow {
  const column = new Map<string, number>();
  const visitors = new Map<string, Set<string>>();
  const edges = new Map<string, { from: string | null; to: string; tests: string[] }>();
  for (const { key, pages } of paths) {
    pages.forEach((page, i) => {
      column.set(page, Math.min(column.get(page) ?? i, i));
      visitors.set(page, (visitors.get(page) ?? new Set()).add(key));
      const from = i === 0 ? null : pages[i - 1];
      const id = `${from ?? ''}>${page}`;
      const edge = edges.get(id) ?? { from, to: page, tests: [] };
      if (!edge.tests.includes(key)) edge.tests.push(key);
      edges.set(id, edge);
    });
  }
  const filled = new Map<number, number>();
  const nodes = [...column]
    .sort((a, b) => a[1] - b[1] || (visitors.get(b[0])?.size ?? 0) - (visitors.get(a[0])?.size ?? 0))
    .map(([path, at]) => {
      const row = filled.get(at) ?? 0;
      filled.set(at, row + 1);
      return { path, column: at, row, tests: visitors.get(path)?.size ?? 0 };
    });
  return { nodes, edges: [...edges.values()], columns: Math.max(0, ...filled.keys()) + 1, rows: Math.max(1, ...filled.values()) };
}
