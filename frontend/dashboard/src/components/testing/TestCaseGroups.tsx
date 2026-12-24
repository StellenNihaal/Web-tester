import type { ReactNode } from 'react';
import type { CrawlBatch } from '../../api/crawlBatches';
import type { TestBatch } from '../../api/testBatches';
import type { TestCaseRecord } from '../../api/testGeneration';
import { Select } from '../ui';
import {
  batchLabel,
  groupByBatch,
  groupByCategory,
  groupByTestBatch,
  testBatchLabel,
  testCategoryLabel,
} from './grouping';
import type { TestingModule } from './testingPaths';

export interface BatchSelectProps {
  batches: CrawlBatch[];
  /** Batch id, or '' for all batches. */
  value: string;
  onChange: (value: string) => void;
  withAll?: boolean;
}

export function BatchSelect({ batches, value, onChange, withAll = false }: BatchSelectProps) {
  return (
    <Select
      aria-label="Crawl batch"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      options={[
        ...(withAll ? [{ value: '', label: 'All crawl batches' }] : []),
        ...batches.map((b) => ({ value: String(b.id), label: batchLabel(b) })),
      ]}
    />
  );
}

export interface TestBatchSelectProps {
  testBatches: TestBatch[];
  /** Batch id, or '' for all batches. */
  value: string;
  onChange: (value: string) => void;
  /** The batch the AI is writing now: it is named as such. */
  writingId?: number | null;
}

export function TestBatchSelect({ testBatches, value, onChange, writingId = null }: TestBatchSelectProps) {
  return (
    <Select
      aria-label="Test batch"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      options={[
        { value: '', label: 'All test batches' },
        ...testBatches.map((b) => ({
          value: String(b.id),
          label:
            b.id === writingId
              ? `${testBatchLabel(b)} · being written… ${b.test_case_count} test(s) so far`
              : `${testBatchLabel(b)} · ${b.test_case_count} test(s)`,
        })),
      ]}
    />
  );
}

export interface TestCaseGroupsProps {
  module: TestingModule;
  cases: TestCaseRecord[];
  batches: CrawlBatch[];
  testBatches: TestBatch[];
  /** Draws the test cases of one category, with its name. */
  renderCases: (cases: TestCaseRecord[], label: string) => ReactNode;
}

/**
 * Test cases per crawl batch, then per test batch, then per category. API tests have no crawl batch.
 * A name is written out only where it tells groups apart; the lists above the tests show the rest.
 */
export function TestCaseGroups({ module, cases, batches, testBatches, renderCases }: TestCaseGroupsProps) {
  const groups = module === 'frontend' ? groupByBatch(cases, batches) : [{ batch: null, cases }];
  return (
    <div className="space-y-6">
      {groups.map(({ batch, cases: batchCases }) => {
        const testGroups = groupByTestBatch(batchCases, testBatches);
        const title = batch ? batchLabel(batch) : 'Not linked to a crawl';
        return (
          <section key={batch?.id ?? 'none'} aria-label={module === 'frontend' ? title : 'API tests'}>
            {groups.length > 1 && (
              <h3 className="mb-3 flex flex-wrap items-baseline gap-x-2 text-sm font-semibold text-slate-900">
                {title}
                <span className="text-xs font-normal text-slate-500">
                  {batch ? `${batch.page_count} page(s) · ` : ''}
                  {batchCases.length} test(s)
                </span>
              </h3>
            )}
            <div className="space-y-6">
              {testGroups.map(({ testBatch, cases: own }) => {
                const name = testBatch ? testBatchLabel(testBatch) : 'Not part of a test batch';
                return (
                  <div key={testBatch?.id ?? 'none'} role="group" aria-label={name}>
                    {testGroups.length > 1 && (
                      <h4 className="mb-2 flex flex-wrap items-baseline gap-x-2 text-sm font-semibold text-slate-800">
                        {name}
                        <span className="text-xs font-normal text-slate-500">{own.length} test(s)</span>
                      </h4>
                    )}
                    <div className="space-y-4">
                      {groupByCategory(own, (tc) => tc.category).map(({ category, items }) => {
                        const label = testCategoryLabel(category);
                        return (
                          <div key={category} role="group" aria-label={label}>
                            {renderCases(items, label)}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        );
      })}
    </div>
  );
}
