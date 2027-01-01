import type { CrawlBatch } from '../../api/crawlBatches';
import { Select } from '../ui';
import { batchLabel } from './grouping';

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
