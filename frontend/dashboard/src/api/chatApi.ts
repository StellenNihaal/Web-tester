import { apiRequest } from './client';
import type { BackgroundJob } from './jobsApi';
import type { EnvironmentType } from './projects';

export type Verdict = 'app' | 'test' | 'blocked' | 'unclear';

export interface FailureItem {
  result_id: number;
  run_id: number;
  module: 'frontend' | 'backend';
  test_case_id: number;
  title: string;
  target: string;
  /** Who is wrong: the website, the test, something in between, or not known. */
  verdict: Verdict;
  cause: string;
  reason: string;
  fix: string;
  /** Places in the code, such as "cart.py:9, shop.py:20"; empty when none is known. */
  places: string;
  bug_id: number | null;
  by_ai: boolean;
}

export interface JobStep {
  text: string;
  state: 'ok' | 'wrong';
}

/** Forms and screens that an answer can hold, ready to use. */
export type ScreenId =
  | 'add_login' | 'live_login' | 'attach_code' | 'attach_document' | 'schedule' | 'share'
  | 'plan' | 'run' | 'exploration' | 'tests' | 'runs' | 'insights' | 'sources' | 'general' | 'environment' | 'behavior' | 'files' | 'github'
  | 'website' | 'api' | 'seo' | 'code' | 'bugs';

export type ChatCard =
  | { type: 'job'; job_id: number; job_type: string; /** What was done, once it has ended. */ steps?: JobStep[] }
  | { type: 'plan'; count: number }
  | { type: 'run'; run_ids: number[]; total: number; passed: number; failed: number; blocked: number }
  | { type: 'failures'; items: FailureItem[]; prompt: string }
  | { type: 'code'; analysis_id: number | null }
  | { type: 'choices'; options: { label: string; text: string }[]; screens?: ScreenId[] };

export interface ChatMessage {
  id: number;
  role: 'user' | 'assistant';
  text: string;
  card: ChatCard | null;
  created_at: string;
}

/** The project a conversation proposes. The environment is null when the address does not say it. */
export interface ProjectDraft {
  name: string;
  base_url: string;
  api_base_url: string | null;
  environment_type: EnvironmentType | null;
  sign_in: 'none' | 'account';
  focus: string | null;
}

export interface ChatSessionSummary {
  id: number;
  project_id: number | null;
  project_name: string | null;
  title: string;
  status: 'working' | 'waiting' | 'idle';
  /** What is going on, in a few words. */
  activity?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChatSession extends ChatSessionSummary {
  messages: ChatMessage[];
  waiting_for: 'setup' | 'account' | 'plan' | 'run' | null;
  draft: ProjectDraft | null;
  thinking: boolean;
  /** Jobs that are going on, and the newest exploration. */
  jobs: BackgroundJob[];
  crawl_job_id: number | null;
  proposed_ids: number[];
  /** Approved tests that start when the user says so. */
  ready_ids?: number[];
  run_ids: number[];
  /** Only before there is a project. */
  ai_model?: string | null;
  /** Failed tests of the newest run that nobody has looked at. */
  failed_count: number;
  documents: { name: string; chars: number; cut: boolean }[];
}

const SESSIONS = '/api/v1/chat/sessions';
const SESSIONS_CHANGED = 'wt-sessions-changed';

/** Tells the sidebar that a conversation or a project is new or has changed. */
export function sessionsChanged(): void {
  window.dispatchEvent(new Event(SESSIONS_CHANGED));
}

export function onSessionsChanged(handler: () => void): () => void {
  window.addEventListener(SESSIONS_CHANGED, handler);
  return () => window.removeEventListener(SESSIONS_CHANGED, handler);
}

function post<T>(path: string, body?: unknown): Promise<T> {
  return apiRequest<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });
}

export function listSessions(projectId?: number | null): Promise<ChatSessionSummary[]> {
  return apiRequest<ChatSessionSummary[]>(`${SESSIONS}?limit=30${projectId ? `&project_id=${projectId}` : ''}`);
}

/** Without a text, an empty conversation about the project. */
/** `aiModel` is for a website that has no project yet. */
export function startSession(text: string | null, projectId?: number | null, aiModel: string | null = null): Promise<ChatSession> {
  return post<ChatSession>(SESSIONS, { text, project_id: projectId ?? null, ...(aiModel ? { ai_model: aiModel } : {}) });
}

/** Before there is a project; then it is a setting of the project. */
export function switchSessionModel(id: number, aiModel: string | null): Promise<ChatSession> {
  return apiRequest<ChatSession>(`${SESSIONS}/${id}`, { method: 'PATCH', body: JSON.stringify({ ai_model: aiModel }) });
}

export function getSession(id: number): Promise<ChatSession> {
  return apiRequest<ChatSession>(`${SESSIONS}/${id}`);
}

export function deleteSession(id: number): Promise<void> {
  return apiRequest<void>(`${SESSIONS}/${id}`, { method: 'DELETE' });
}

/** Does something in a new conversation of a project. If it fails, no empty one is left. Answers with its id. */
export async function inNewSession(projectId: number, work: (sessionId: number) => Promise<unknown>): Promise<number> {
  const session = await startSession(null, projectId);
  try {
    await work(session.id);
  } catch (err) {
    await deleteSession(session.id).catch(() => undefined);
    throw err;
  }
  sessionsChanged();
  return session.id;
}

export function sendMessage(id: number, text: string): Promise<ChatSession> {
  return post<ChatSession>(`${SESSIONS}/${id}/messages`, { text });
}

/** Stops the answer that is being written. Jobs go on. */
export function stopAnswer(id: number): Promise<ChatSession> {
  return post<ChatSession>(`${SESSIONS}/${id}/stop`);
}

export function createSessionProject(id: number, draft: ProjectDraft): Promise<ChatSession> {
  return post<ChatSession>(`${SESSIONS}/${id}/create-project`, draft);
}

/** `added` is false when the user goes on without a test account. */
export function answerAccount(id: number, added: boolean): Promise<ChatSession> {
  return post<ChatSession>(`${SESSIONS}/${id}/account?added=${added}`);
}

/** A login was saved: the agent logs in with it and goes on with what waited for it. */
export function loginAdded(id: number): Promise<ChatSession> {
  return post<ChatSession>(`${SESSIONS}/${id}/login`);
}

export function applyPlan(
  id: number,
  plan: { test_case_ids: number[]; run: boolean; confirm_destructive: boolean },
): Promise<ChatSession> {
  return post<ChatSession>(`${SESSIONS}/${id}/plan`, plan);
}

export function leavePlan(id: number): Promise<ChatSession> {
  return apiRequest<ChatSession>(`${SESSIONS}/${id}/plan`, { method: 'DELETE' });
}

/** Starts the tests that are ready. */
export function startReadyRun(id: number): Promise<ChatSession> {
  return post<ChatSession>(`${SESSIONS}/${id}/run`);
}

export function leaveReadyRun(id: number): Promise<ChatSession> {
  return apiRequest<ChatSession>(`${SESSIONS}/${id}/run`, { method: 'DELETE' });
}

export function lookAtFailures(id: number): Promise<ChatSession> {
  return post<ChatSession>(`${SESSIONS}/${id}/failures`);
}

export function attachCode(
  id: number,
  payload: { upload_id: string; source_name: string; use_ai: boolean },
): Promise<ChatSession> {
  return post<ChatSession>(`${SESSIONS}/${id}/code`, payload);
}

export function attachDocument(id: number, file: File): Promise<ChatSession> {
  return apiRequest<ChatSession>(`${SESSIONS}/${id}/documents?name=${encodeURIComponent(file.name)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/octet-stream' },
    body: file,
  });
}

/** `tick` makes the browser fetch the picture again. */
export function liveViewUrl(jobId: number, tick: number): string {
  return `/api/api/v1/chat/jobs/${jobId}/live-view?t=${tick}`;
}

/** The test and the step that a live picture shows. */
export interface LiveStep {
  test_case_id: number;
  title: string;
  /** 0 while the first page opens. */
  step: number;
  steps: number;
  label: string;
  /** opening: the next test, its browser is not there yet; ended: its browser is closed and the result is being saved. */
  phase?: 'opening' | 'running' | 'ended';
  version?: string;
  url: string;
  /** Since the test began. */
  seconds: number;
  log: { step: number; status: 'passed' | 'failed' | 'error'; at: number; ms: number; url: string }[];
  network: { method: string; url: string; status: number | null; kind: string }[];
  console: string[];
}

/** Answers when there is something newer than `after`; null when nothing new came for some seconds. */
export function getLiveStep(jobId: number, after: string): Promise<LiveStep | null> {
  return apiRequest<LiveStep | null>(`/api/v1/chat/jobs/${jobId}/live-step?after=${after}`);
}

export interface LivePictureData {
  picture: Blob;
  testId: number | null;
}

/** The pictures of a running test, as they come: a line of JSON with the size, then the picture. Ends after some seconds. */
export async function readLiveFilm(jobId: number, onPicture: (picture: LivePictureData) => void, signal: AbortSignal): Promise<void> {
  const response = await fetch(`/api/api/v1/chat/jobs/${jobId}/live-film`, { credentials: 'include', signal });
  if (!response.ok || !response.body) throw new Error('No picture');
  const reader = response.body.getReader();
  let held = new Uint8Array();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    const all = new Uint8Array(held.length + value.length);
    all.set(held);
    all.set(value, held.length);
    held = all;
    let newest: LivePictureData | null = null;
    for (;;) {
      const line = held.indexOf(10);
      if (line < 0) break;
      const head = JSON.parse(new TextDecoder().decode(held.subarray(0, line))) as { size: number; test_case_id: number | null };
      const end = line + 1 + head.size;
      if (held.length < end) break;
      newest = { picture: new Blob([held.slice(line + 1, end)], { type: 'image/jpeg' }), testId: head.test_case_id };
      held = held.slice(end);
    }
    // On a slow connection several arrive at once: only the last one is worth showing.
    if (newest) onPicture(newest);
  }
}

// Files chosen before the conversation or its project exists. They stay in this browser tab until then.
const held = new Map<number, { documents: File[]; code: File | null }>();

export function holdFiles(sessionId: number, files: { documents: File[]; code: File | null }): void {
  if (files.documents.length || files.code) held.set(sessionId, files);
}

export function takeHeldFiles(sessionId: number): { documents: File[]; code: File | null } | null {
  const files = held.get(sessionId) ?? null;
  held.delete(sessionId);
  return files;
}
