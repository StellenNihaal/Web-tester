import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import type { TestResultRecord, TestRunRecord } from '../api/executions';
import App from '../App';
import { troubledTests } from '../components/testing/ProjectInsights';

const AT = '2026-12-31T10:00:00Z';
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const run = (id: number, module: string, passed: number, failed: number) => ({
  id, project_id: 1, module_type: module, status: 'completed', total_tests: passed + failed, passed_tests: passed, failed_tests: failed, error_tests: 0, created_at: AT,
});

describe('Schedules and insights', () => {
  let schedules: Record<string, unknown>[];
  let sent: { method: string; url: string; body: Record<string, unknown> | null }[];

  beforeEach(() => {
    schedules = [];
    sent = [];
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url.endsWith('/ai/models')) return json({ models: [], automatic: [] });
      if (method !== 'GET') {
        const body = init?.body ? JSON.parse(String(init.body)) : null;
        sent.push({ method, url, body });
        if (method === 'DELETE') {
          schedules = [];
          return new Response(null, { status: 204 });
        }
        const saved = {
          ...(schedules[0] ?? { id: 4, project_id: 1, project_name: 'Shop', next_run_at: AT, last_run_at: null, last_run_ids: [], last_note: null }),
          ...body,
          ...(url.endsWith('/run') ? { last_note: 'Started 3 tests.', last_run_ids: [90] } : {}),
        };
        schedules = [saved];
        return json(saved);
      }
      if (url.endsWith('/v1/schedules')) return json(schedules);
      if (url.endsWith('/v1/projects')) return json([{ id: 1, name: 'Shop', base_url: 'https://s.com', environment_type: 'staging', allowed_domains: [], created_at: AT, updated_at: AT }]);
      if (url.endsWith('/frontend/runs')) return json([run(90, 'frontend', 3, 1), { ...run(91, 'frontend', 0, 0), status: 'running' }]);
      if (url.endsWith('/backend/runs')) return json([run(89, 'backend', 4, 0)]);
      if (url.endsWith('/runs/90/results')) return json([{ id: 1, test_run_id: 90, test_case_id: 12, test_title: '[FE-2] Coupon works', status: 'failed' }]);
      if (url.endsWith('/v1/projects/1')) return json({ id: 1, name: 'Shop', base_url: 'https://s.com', environment_type: 'staging', allowed_domains: [], created_at: AT, updated_at: AT });
      if (url.endsWith('/overview')) {
        return json({
          project_id: 1, may_share: true, pages: 1, endpoints: 0, tests: 1, approved_tests: 1, runs: 3, schedules: 0, latest: { passed: 0, failed: 1, blocked: 0 },
          last_results: { run_ids: [90, 89], passed: 7, failed: 1, blocked: 0, finished_at: AT }, login: null, crawl_job_id: null, code_source: null, documents: [], test_files: [], outputs: [],
        });
      }
      return json([]);
    });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  const open = (path: string) =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>,
    );

  it('creates, runs, pauses and deletes a schedule', async () => {
    open('/schedules');
    expect(await screen.findByText('No schedules yet')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'New Schedule' }));
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Every Friday' } });
    fireEvent.change(screen.getByLabelText('How often'), { target: { value: 'weekly' } });
    fireEvent.change(screen.getByLabelText('Day of the week'), { target: { value: '4' } });
    fireEvent.change(screen.getByLabelText('Time'), { target: { value: '03:30' } });
    fireEvent.change(screen.getByLabelText('Time zone'), { target: { value: 'Europe/Berlin' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create Schedule' }));
    const row = await screen.findByRole('listitem', { name: 'Every Friday' });
    expect(within(row).getByText(/Every Friday at 03:30 \(Europe\/Berlin\)/)).toBeTruthy();
    expect(sent[0]).toMatchObject({ url: expect.stringContaining('/projects/1/schedules'), body: { frequency: 'weekly', weekday: 4, hour: 3, minute: 30 } });

    fireEvent.click(within(row).getByRole('button', { name: 'Run Now' }));
    expect((await screen.findAllByText('Started 3 tests.')).length).toBeGreaterThan(0);
    await waitFor(() => expect((screen.getByRole('button', { name: 'Pause' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    expect(await screen.findByText('Paused')).toBeTruthy();
    expect(sent[2]).toMatchObject({ method: 'PUT', body: { is_active: false, name: 'Every Friday' } });

    fireEvent.click(screen.getByRole('button', { name: 'Delete Every Friday' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText('No schedules yet')).toBeTruthy();
  });

  it('shows the finished runs of both kinds of tests, and the tests that failed', async () => {
    open('/insights?project=1');
    expect(await screen.findByText('88%')).toBeTruthy(); // 7 of 8, without the run that is going on
    expect(screen.getByRole('link', { name: 'Run 90: 3 passed, 1 failed, 0 blocked' })).toBeTruthy();
    expect(screen.queryByRole('link', { name: /Run 91/ })).toBeNull();
    expect(await screen.findByText('Coupon works')).toBeTruthy();
    expect(screen.getByText('Never passed')).toBeTruthy();
  });

  it('tells a test that sometimes passes from one that never does', () => {
    const runs = [run(1, 'frontend', 1, 1), run(2, 'backend', 1, 1)] as unknown as TestRunRecord[];
    const result = (test_run_id: number, test_case_id: number, status: string) => ({ test_run_id, test_case_id, status }) as TestResultRecord;
    const found = troubledTests(runs, [
      result(1, 1, 'passed'), result(2, 1, 'passed'), result(1, 2, 'failed'), result(2, 2, 'passed'), result(1, 3, 'error'), result(2, 3, 'failed'), result(2, 4, 'skipped'),
    ]);
    expect(found.map((t) => [t.id, t.wrong, t.ran])).toEqual([[3, 2, 2], [2, 1, 2]]);
  });
});
