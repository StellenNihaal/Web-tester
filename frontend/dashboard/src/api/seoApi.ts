import { apiRequest } from './client';
import type { BackgroundJob } from './jobsApi';

export type SeoSeverity = 'high' | 'medium' | 'low';

export interface SeoProblem {
  code: string;
  area: string;
  severity: SeoSeverity;
  title: string;
  why: string;
  fix: string;
  pages: { url: string; detail: string }[];
}

export interface SeoPageResult {
  url: string;
  title: string;
  status: number | null;
  load_ms: number | null;
  score: number;
  problem_count: number;
}

export interface SeoReportSummary {
  id: number;
  project_id: number;
  crawl_batch_id: number | null;
  score: number;
  pages_checked: number;
  /** Kinds of problems, not pages. */
  high_count: number;
  medium_count: number;
  low_count: number;
  created_at: string;
}

export interface SeoReport extends SeoReportSummary {
  results: {
    problems: SeoProblem[];
    pages: SeoPageResult[];
    notes: string[];
    suggestions: { url: string; title: string; description: string }[];
  };
}

/** Newest first, without the problems. */
export function listSeoReports(projectId: number): Promise<SeoReportSummary[]> {
  return apiRequest<SeoReportSummary[]>(`/api/v1/projects/${projectId}/seo/reports`);
}

export function getSeoReport(reportId: number): Promise<SeoReport> {
  return apiRequest<SeoReport>(`/api/v1/seo/reports/${reportId}`);
}

export function enqueueSeoCheckJob(
  projectId: number,
  payload: { crawl_batch_id: number; suggest_texts: boolean },
): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/projects/${projectId}/jobs/seo-check`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}
