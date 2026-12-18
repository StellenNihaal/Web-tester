import { apiRequest } from './client';
import type { TestingModule } from '../components/testing/testingPaths';

/** The tests written by one click on Generate. */
export interface TestBatch {
  /** Matches generation_job_id of its tests. */
  id: number;
  /** Counts the project's own test batches of this module, starting at 1. */
  number: number;
  crawl_batch_id: number | null;
  test_case_count: number;
  created_at: string;
}

/** Newest first. */
export function listTestBatches(module: TestingModule, projectId: number): Promise<TestBatch[]> {
  return apiRequest<TestBatch[]>(`/api/v1/projects/${projectId}/test-batches?module_type=${module}`);
}
