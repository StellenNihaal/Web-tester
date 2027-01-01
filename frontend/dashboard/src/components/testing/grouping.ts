import { formatDateTime } from '../dateTime';
import type { CrawlBatch } from '../../api/crawlBatches';
import type { BackgroundJob } from '../../api/jobsApi';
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

/** The name of a run: the test batch(es) its tests came from. */
export function runBatchLabel(run: { test_batch_numbers?: number[] }): string {
  const numbers = run.test_batch_numbers ?? [];
  if (numbers.length === 0) return 'No test batch';
  return `Test batch ${numbers.join(', ')}`;
}

export function batchLabel(batch: CrawlBatch): string {
  return `Crawl batch ${batch.number} · ${formatDateTime(batch.created_at)}`;
}
