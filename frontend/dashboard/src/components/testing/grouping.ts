import { formatDateTime } from '../dateTime';
import type { CrawlBatch } from '../../api/crawlBatches';
import type { BackgroundJob } from '../../api/jobsApi';
import type { TestBatch } from '../../api/testBatches';
import type { TestCaseRecord } from '../../api/testGeneration';
import type { BadgeTone } from '../ui';

const CATEGORY_LABELS: Record<string, string> = {
  authentication: 'Login & sign-up',
  company: 'Company',
  contact: 'Contact & demo',
  error: 'Broken pages',
  home: 'Home page',
  legal: 'Legal',
  other: 'Other pages',
  pricing: 'Pricing',
  product: 'Products & features',
  resources: 'Blog, docs & help',
  signed_in: 'After login',
  solutions: 'Solutions & industries',
};

/** Name of a page category. */
export function pageCategoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? testCategoryLabel(category);
}

/**
 * The tests of a project that a run already holds: 'running', or 'waiting' while the run is queued.
 * They must not be started a second time.
 */
export function testsInRuns(jobs: BackgroundJob[], projectId: number): Map<number, 'running' | 'waiting'> {
  const held = new Map<number, 'running' | 'waiting'>();
  for (const job of jobs) {
    if (job.project_id !== projectId || !job.job_type.endsWith('_execution')) continue;
    if (job.status !== 'running' && job.status !== 'queued') continue;
    for (const id of job.test_case_ids ?? []) {
      if (held.get(id) !== 'running') held.set(id, job.status === 'running' ? 'running' : 'waiting');
    }
  }
  return held;
}

/** How the state of a test is shown. New tests are ready at once; "New" and "Changed" are from before that. */
export function testStatus(status: string): { label: string; tone: BadgeTone } {
  switch (status) {
    case 'approved':
      return { label: 'Ready', tone: 'green' };
    case 'pending':
      return { label: 'New', tone: 'amber' };
    case 'invalidated':
      return { label: 'Changed', tone: 'blue' };
    case 'rejected':
      return { label: 'Rejected', tone: 'red' };
    default:
      return { label: status, tone: 'neutral' };
  }
}

export function resultTone(status: string, withWarnings = false): BadgeTone {
  if (withWarnings) return 'amber';
  return status === 'passed' ? 'green' : status === 'failed' ? 'red' : status === 'error' ? 'amber' : 'neutral';
}

export function resultLabel(status: string, withWarnings = false): string {
  if (withWarnings) return 'Passed with warnings';
  return status === 'error' ? 'Blocked' : statusLabel(status);
}

/** "[FE-001] Open the menu" -> "Open the menu", "[console_error] Checkout" -> "Checkout" */
export function plainTitle(title: string): string {
  return title.replace(/^(\[[\w-]+\]\s*)+/, '') || title;
}

/** "form_validation" -> "Form validation", "ui_interaction" -> "UI interaction" */
export function testCategoryLabel(category: string): string {
  const words = category.replace(/[_-]+/g, ' ').trim();
  return (words.charAt(0).toUpperCase() + words.slice(1)).replace(/^(ui|api)\b/i, (w) => w.toUpperCase());
}

type Named = Pick<TestCaseRecord, 'id' | 'category' | 'module_type'>;

/** What a test is about, for a list of tests of both kinds. */
export function useCaseOf(test: Named): string {
  return `${test.module_type === 'backend' ? 'API: ' : ''}${testCategoryLabel(test.category)}`;
}

/** A short name for a test that stays the same, such as "CHECKOUT-011". */
export function testCode(test: Named): string {
  const words = test.category.toUpperCase().replace(/[^A-Z0-9]+/g, '-').replace(/^-|-$/g, '') || 'TEST';
  return `${test.module_type === 'backend' && !words.startsWith('API') ? 'API-' : ''}${words}-${String(test.id).padStart(3, '0')}`;
}

/** "PASSED_WITH_WARNINGS" -> "Passed with warnings" */
export function statusLabel(status: string): string {
  return testCategoryLabel(status.toLowerCase());
}

export interface CategoryGroup<T> {
  category: string;
  items: T[];
}

/** Groups in alphabetical order; items keep their own order. */
export function groupByCategory<T>(items: T[], categoryOf: (item: T) => string): CategoryGroup<T>[] {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const category = categoryOf(item) || 'other';
    groups.set(category, [...(groups.get(category) ?? []), item]);
  }
  return [...groups]
    .map(([category, grouped]) => ({ category, items: grouped }))
    .sort((a, b) => a.category.localeCompare(b.category));
}

export interface BatchGroup {
  /** null: tests that do not come from a recorded crawl. */
  batch: CrawlBatch | null;
  cases: TestCaseRecord[];
}

/** One group per crawl that has tests, newest crawl first. */
export function groupByBatch(cases: TestCaseRecord[], batches: CrawlBatch[]): BatchGroup[] {
  const known = new Set(batches.map((b) => b.id));
  const groups: BatchGroup[] = batches.map((batch) => ({
    batch,
    cases: cases.filter((tc) => tc.crawl_batch_id === batch.id),
  }));
  groups.push({ batch: null, cases: cases.filter((tc) => !known.has(tc.crawl_batch_id ?? -1)) });
  return groups.filter((group) => group.cases.length > 0);
}

/** One group per test batch that has tests, newest first. Without batches: one group without a name. */
export function groupByTestBatch(
  cases: TestCaseRecord[],
  testBatches: TestBatch[],
): { testBatch: TestBatch | null; cases: TestCaseRecord[] }[] {
  const known = new Set(testBatches.map((b) => b.id));
  return [
    ...testBatches.map((testBatch) => ({
      testBatch,
      cases: cases.filter((tc) => tc.generation_job_id === testBatch.id),
    })),
    { testBatch: null, cases: cases.filter((tc) => !known.has(tc.generation_job_id ?? -1)) },
  ].filter((group) => group.cases.length > 0);
}

export function testBatchLabel(batch: TestBatch): string {
  return `Test batch ${batch.number} · ${formatDateTime(batch.created_at)}`;
}

/** The name of a run: the test batch(es) its tests came from. */
export function runBatchLabel(run: { test_batch_numbers?: number[] }): string {
  const numbers = run.test_batch_numbers ?? [];
  if (numbers.length === 0) return 'No test batch';
  return `Test batch ${numbers.join(', ')}`;
}

export function testBatchName(number: number): string {
  return number === 0 ? 'Tests without a batch' : `Test batch ${number}`;
}

export function batchLabel(batch: CrawlBatch): string {
  return `Crawl batch ${batch.number} · ${formatDateTime(batch.created_at)}`;
}

/** Results with the one that ran last first; equal times keep the newer result first. */
export function latestRunFirst<T extends { id: number; executed_at?: string | null }>(rows: T[]): T[] {
  const ranAt = (r: T) => (r.executed_at ? new Date(r.executed_at).getTime() : 0);
  return [...rows].sort((a, b) => ranAt(b) - ranAt(a) || b.id - a.id);
}
