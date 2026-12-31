import { apiRequest } from './client';
import type { TestResultRecord } from './executions';

export interface ProjectDocument {
  id: number;
  kind: 'requirement' | 'brief';
  name: string;
  chars: number;
  /** Only the first part was kept. */
  cut: boolean;
  created_at: string;
}

export interface LoginState {
  profile_id: number;
  name: string;
  /** As far as is known: from the last exploration, or a login since then. */
  state: 'ok' | 'failed' | 'unknown';
  message: string | null;
  checked_at: string | null;
}

export interface ProjectOutput {
  kind: 'brief' | 'report' | 'code' | 'seo';
  id: number;
  title: string;
  module: 'frontend' | 'backend' | null;
  created_at: string;
}

export interface TestFile {
  name: string;
  size_bytes: number;
  /** What the file is, for the AI that writes the tests. */
  note?: string | null;
}

export interface ProjectOverview {
  project_id: number;
  /** Members can use a project, but not share or delete it. */
  may_share: boolean;
  pages: number;
  endpoints: number;
  tests: number;
  approved_tests: number;
  runs: number;
  schedules: number;
  last_results: { run_ids: number[]; passed: number; failed: number; blocked: number; finished_at: string | null } | null;
  /** The tests by their newest result. */
  latest: { passed: number; failed: number; blocked: number };
  login: LoginState | null;
  crawl_job_id: number | null;
  code_source: string | null;
  documents: ProjectDocument[];
  environments?: number;
  /** Whether a workflow on GitHub can start tests: no key, an unused key, or one that was used. */
  github?: 'none' | 'key' | 'connected';
  test_files: TestFile[];
  outputs: ProjectOutput[];
}

export interface ActivityItem {
  id: number;
  text: string;
  who: string;
  action: string;
  created_at: string;
}

export interface ProjectMember {
  user_id: number;
  email: string;
  name: string | null;
  is_owner: boolean;
}

const base = (projectId: number) => `/api/v1/projects/${projectId}`;
const named = (path: string, name: string) => `${path}?name=${encodeURIComponent(name)}`;
const sendFile = (path: string, file: File) =>
  ({ path: named(path, file.name), init: { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file } }) as const;

export function getProjectOverview(projectId: number): Promise<ProjectOverview> {
  return apiRequest<ProjectOverview>(`${base(projectId)}/overview`);
}

export interface LatestResult {
  test_case_id: number;
  run_id: number;
  status: 'passed' | 'failed' | 'error' | 'skipped';
  executed_at: string;
  result_id: number;
  /** In a few words, when it did not pass; the same words for the same cause. */
  cause: string | null;
  /** It stopped because the website did not let it in. */
  at_login: boolean;
  /** Passed before and does not now, or the other way round. */
  change: 'broke' | 'recovered' | null;
}

/** The newest result of every test that has ever run. */
export function getLatestResults(projectId: number): Promise<LatestResult[]> {
  return apiRequest<LatestResult[]>(`${base(projectId)}/latest-results`);
}

export interface ExplorationNotes {
  explored_at: string;
  pages: number;
  behind_login: number;
  /** The AI has explained the website. */
  has_explanation: boolean;
  /** Items may hold `code` and **bold**. `by_ai`: an explanation; the others are facts from the pages. */
  sections: { title: string; items: string[]; by_ai: boolean }[];
}

/** null as long as nothing was explored. */
export function getExplorationNotes(projectId: number): Promise<ExplorationNotes | null> {
  return apiRequest<ExplorationNotes | null>(`${base(projectId)}/exploration-notes`);
}

/** The results of one test, newest first. */
export function getTestHistory(projectId: number, testCaseId: number): Promise<TestResultRecord[]> {
  return apiRequest<TestResultRecord[]>(`${base(projectId)}/test-cases/${testCaseId}/results`);
}

/** Newest first; `beforeId` continues after the last entry shown. */
export function getActivity(projectId: number, beforeId?: number): Promise<ActivityItem[]> {
  return apiRequest<ActivityItem[]>(`${base(projectId)}/activity?limit=50${beforeId ? `&before_id=${beforeId}` : ''}`);
}

export function addProjectDocument(projectId: number, file: File): Promise<ProjectDocument> {
  const { path, init } = sendFile(`${base(projectId)}/documents`, file);
  return apiRequest<ProjectDocument>(path, init);
}

export function getProjectDocument(projectId: number, documentId: number): Promise<ProjectDocument & { text: string }> {
  return apiRequest(`${base(projectId)}/documents/${documentId}`);
}

export function deleteProjectDocument(projectId: number, documentId: number): Promise<void> {
  return apiRequest<void>(`${base(projectId)}/documents/${documentId}`, { method: 'DELETE' });
}

export function addTestFile(projectId: number, file: File): Promise<{ name: string; size_bytes: number }> {
  const { path, init } = sendFile(`${base(projectId)}/test-files`, file);
  return apiRequest(path, init);
}

export function describeTestFile(projectId: number, name: string, note: string): Promise<TestFile> {
  return apiRequest<TestFile>(named(`${base(projectId)}/test-files`, name), { method: 'PATCH', body: JSON.stringify({ note }) });
}

export function deleteTestFile(projectId: number, name: string): Promise<void> {
  return apiRequest<void>(named(`${base(projectId)}/test-files`, name), { method: 'DELETE' });
}

/** The server fetches a public repository; the answer is used like that of an upload. */
export function fetchFromGitHub(projectId: number, address: string): Promise<{ upload_id: string; size_bytes: number; source_name: string }> {
  return apiRequest(`${base(projectId)}/code/github`, { method: 'POST', body: JSON.stringify({ address }) });
}

export function listMembers(projectId: number): Promise<ProjectMember[]> {
  return apiRequest<ProjectMember[]>(`${base(projectId)}/members`);
}

export function addMember(projectId: number, email: string): Promise<ProjectMember> {
  return apiRequest<ProjectMember>(`${base(projectId)}/members`, { method: 'POST', body: JSON.stringify({ email }) });
}

export function removeMember(projectId: number, userId: number): Promise<void> {
  return apiRequest<void>(`${base(projectId)}/members/${userId}`, { method: 'DELETE' });
}
