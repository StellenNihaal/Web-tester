import { apiRequest } from './client';
import type { BackgroundJob } from './jobsApi';

export type CodeSeverity = 'critical' | 'high' | 'medium' | 'low';

export interface CodeFinding {
  rule: string;
  source: 'rule' | 'ai';
  severity: CodeSeverity;
  area: string;
  title: string;
  why: string;
  fix: string;
  file: string;
  line: number;
  code: string;
  /** What to write instead; often empty. */
  fixed_code: string;
  note: string;
}

export interface CodeRoute {
  method: string;
  path: string;
  kind: 'api' | 'page';
  framework: string;
  file: string;
  line: number;
  auth_required: boolean;
}

export interface CodeAnalysisSummary {
  id: number;
  project_id: number;
  source_name: string;
  /** The AI may read this code. */
  ai_used: boolean;
  files_checked: number;
  endpoint_count: number;
  critical_count: number;
  high_count: number;
  medium_count: number;
  low_count: number;
  created_at: string;
}

export interface CodeAnalysis extends CodeAnalysisSummary {
  results: {
    languages: { name: string; files: number }[];
    frameworks: string[];
    findings: CodeFinding[];
    routes: CodeRoute[];
    notes: string[];
  };
}

export interface CodeOptions {
  /** Whether a folder on the server can be read (CODE_FOLDERS). */
  folders_allowed: boolean;
  ai_available: boolean;
  /** The backup AI uses free models, whose providers mostly keep what they get. */
  ai_may_keep_code: boolean;
  max_upload_bytes: number;
}

export function getCodeOptions(projectId: number): Promise<CodeOptions> {
  return apiRequest<CodeOptions>(`/api/v1/projects/${projectId}/code/options`);
}

/** Newest first, without the findings. */
export function listCodeAnalyses(projectId: number): Promise<CodeAnalysisSummary[]> {
  return apiRequest<CodeAnalysisSummary[]>(`/api/v1/projects/${projectId}/code/analyses`);
}

export function getCodeAnalysis(analysisId: number): Promise<CodeAnalysis> {
  return apiRequest<CodeAnalysis>(`/api/v1/code/analyses/${analysisId}`);
}

export function deleteCodeAnalysis(analysisId: number): Promise<void> {
  return apiRequest<void>(`/api/v1/code/analyses/${analysisId}`, { method: 'DELETE' });
}

export function uploadCode(projectId: number, file: File): Promise<{ upload_id: string; size_bytes: number }> {
  return apiRequest(`/api/v1/projects/${projectId}/code/upload`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/zip' },
    body: file,
  });
}

export function enqueueCodeAnalysisJob(
  projectId: number,
  payload: { upload_id?: string; folder?: string; source_name?: string; use_ai: boolean; generate_tests: boolean },
): Promise<BackgroundJob> {
  return apiRequest<BackgroundJob>(`/api/v1/projects/${projectId}/jobs/code-analysis`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}
