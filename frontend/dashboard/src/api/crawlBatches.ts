import { apiRequest } from './client';
import type { TestingModule } from '../components/testing/testingPaths';

/** One crawl: its pages, their categories, and the tests generated from them. */
export interface CrawlBatch {
  id: number;
  /** Counts the project's own crawls, starting at 1. */
  number: number;
  start_url: string;
  page_count: number;
  test_case_count: number;
  /** Page category -> number of pages. Empty for old crawls whose pages were not kept. */
  page_categories: Record<string, number>;
  created_at: string;
}

/** Newest first. Only the frontend module has crawls. */
export async function listCrawlBatches(
  module: TestingModule,
  projectId: number,
): Promise<CrawlBatch[]> {
  if (module === 'backend') return [];
  return apiRequest<CrawlBatch[]>(`/api/v1/projects/${projectId}/frontend/crawl-batches`);
}
