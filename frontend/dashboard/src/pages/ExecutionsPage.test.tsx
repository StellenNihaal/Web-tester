import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

describe('Test Execution Module', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('lists one line per test batch, per module, and opens its newest results', async () => {
    const feRuns = [
      {
        id: 501,
        project_id: 1,
        module_type: 'frontend',
        status: 'completed',
        total_tests: 1,
        passed_tests: 1,
        failed_tests: 0,
        error_tests: 0,
        test_batch_numbers: [2, 3],
        created_at: '2026-12-08T10:05:00Z',
      },
    ];
    const beRuns = [
      {
        id: 502,
        project_id: 1,
        module_type: 'backend',
        status: 'completed',
        total_tests: 1,
        passed_tests: 1,
        failed_tests: 0,
        error_tests: 0,
        test_batch_numbers: [],
        created_at: '2026-12-08T10:05:00Z',
      },
    ];

    const results = [
      {
        id: 900,
        test_run_id: 501,
        test_case_id: 11,
        status: 'passed',
        duration_ms: 340,
        actual_result: 'All assertions passed.',
        with_warnings: true,
        step_outcomes: ['error'],
        step_notes: ['This step did not work. The test went on.'],
        review: {
          goal_reached: 'yes',
          reason: 'The login form is shown.',
          evidence: 'Sign in',
        },
        artifacts: [
          {
            id: 1,
            test_result_id: 900,
            artifact_type: 'video',
            file_path: 'recordings/run_501_result_900.webm',
            mime_type: 'video/webm',
            size_bytes: 193800,
            created_at: '2026-04-12T10:01:00Z',
          },
          {
            id: 2,
            test_result_id: 900,
            artifact_type: 'screenshot',
            file_path: 'screenshots/run_501_result_900_step_01_click.png',
            mime_type: 'image/png',
            size_bytes: 20507,
            created_at: '2026-04-12T10:01:00Z',
          },
          {
            id: 3,
            test_result_id: 900,
            artifact_type: 'trace',
            file_path: 'traces/run_501_result_900_trace.zip',
            mime_type: 'application/zip',
            size_bytes: 244666,
            created_at: '2026-04-12T10:01:00Z',
          },
        ],
      },
    ];

    const startedAgain: unknown[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';

      if (url.endsWith('/projects/1/jobs/run-frontend') && method === 'POST') {
        startedAgain.push(JSON.parse(String(init?.body)));
        return {
          ok: true,
          status: 202,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ id: 77, project_id: 1, job_type: 'frontend_execution', status: 'queued', progress: 0 }),
        } as Response;
      }

      if (url.endsWith('/api/health')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ status: 'ok', database: 'connected' }),
        } as Response;
      }
      if (url.endsWith('/api/api/v1/projects')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            {
              id: 1,
              owner_id: 1,
              name: 'Exec App',
              base_url: 'https://app.example.com',
              api_base_url: 'https://api.example.com',
              swagger_url: null,
              allowed_domains: ['app.example.com'],
              environment_type: 'staging',
              target_verified: true,
              created_at: '2026-12-08T10:00:00Z',
              updated_at: '2026-12-08T10:00:00Z',
            },
          ],
        } as Response;
      }
      const summary = (number: number) => ({
        number,
        test_case_count: 4,
        tested: 1,
        passed: 1,
        failed: 0,
        blocked: 0,
        with_warnings: 0,
        last_run_at: '2026-12-08T10:05:00Z',
        active_run_ids: [],
      });
      if (url.endsWith('/projects/1/frontend/batch-results')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [summary(2)],
        } as Response;
      }
      if (url.endsWith('/projects/1/backend/batch-results')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [summary(0)],
        } as Response;
      }
      if (url.endsWith('/projects/1/frontend/batch-results/2')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            number: 2,
            test_case_count: 4,
            results,
            runs: [feRuns[0]],
            active_run_ids: [],
          }),
        } as Response;
      }
      if (url.includes('/frontend/runs') && method === 'GET') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [...feRuns],
        } as Response;
      }
      if (url.includes('/backend/runs') && method === 'GET') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [...beRuns],
        } as Response;
      }
      if (url.endsWith('/api/api/v1/runs/501')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => feRuns[0],
        } as Response;
      }
      if (url.endsWith('/api/api/v1/runs/501/results')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => results,
        } as Response;
      }
      if (url.endsWith('/api/api/v1/test-cases/11')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            id: 11,
            module_type: 'frontend',
            target_identifier: '/login',
            expected_result: 'Login form renders',
            is_destructive: false,
            structured_definition: {
              steps: [{ action: 'navigate', url: '/login' }],
            },
          }),
        } as Response;
      }
      if (url.includes('/projects/1/test-cases?module_type=frontend')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            {
              id: 11,
              severity: 'high',
              structured_definition: { priority: 'P1' },
            },
          ],
        } as Response;
      }
      if (url.includes('/api/api/v1/evidence/')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/octet-stream' }),
          blob: async () => new Blob(['mock-evidence'], { type: 'application/octet-stream' }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => [],
      } as Response;
    });

    render(
      <MemoryRouter initialEntries={['/executions']}>
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Test Execution' })).toBeTruthy();
      expect(screen.getByText('Test batch 2')).toBeTruthy();
      expect(screen.getByText('1 of 4 test(s) run')).toBeTruthy();
      expect(screen.getByText('Partly run')).toBeTruthy();
    });
    expect(screen.queryByText('#501')).toBeNull();
    expect(screen.queryByRole('checkbox')).toBeNull(); // tests are started in step 2

    // Open Execution Details page and verify video, screenshot, and trace viewer
    fireEvent.click(screen.getByRole('button', { name: 'Details' }));
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Test batch 2' })).toBeTruthy();
      expect(screen.getByText('1 of 4 test(s) run · the newest result of each test, latest run first')).toBeTruthy();
      expect(screen.getByText('All checks passed.')).toBeTruthy();
    });
    expect(document.querySelector('video')).toBeNull();

    // Every result shows its priority and severity, and the list can be narrowed to one.
    expect(await within(screen.getByRole('table')).findByText('High')).toBeTruthy();
    expect(screen.getByText('P1')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Severity'), {
      target: { value: 'low' },
    });
    expect(screen.getByText('No tests with this severity')).toBeTruthy();
    expect(screen.queryByText('All checks passed.')).toBeNull();
    fireEvent.change(screen.getByLabelText('Severity'), {
      target: { value: 'high' },
    });
    expect(screen.getByText('All checks passed.')).toBeTruthy();

    // Inspect opens everything about the test on top of the page.
    fireEvent.click(screen.getByRole('button', { name: 'Inspect' }));
    const details = await screen.findByRole('dialog', { name: 'Test #11' });
    expect(await within(details).findByText('Open the page /login')).toBeTruthy();
    expect(within(details).getByText('Login form renders')).toBeTruthy();
    expect(within(details).getByText('Passed with warnings')).toBeTruthy();
    expect(within(details).getByRole('img', { name: 'Did not work' })).toBeTruthy();
    expect(within(details).getByText('This step did not work. The test went on.')).toBeTruthy();
    expect(within(within(details).getByRole('region', { name: 'Goal check' })).getByText('Yes')).toBeTruthy();
    await waitFor(() => expect(details.querySelector('video')).toBeTruthy());
    expect(await within(details).findByText('run_501_result_900_step_01_click.png')).toBeTruthy();
    expect(within(details).getByRole('button', { name: 'Download Trace' })).toBeTruthy();
    fireEvent.click(within(details).getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).toBeNull();

    // Run again starts the same test with the same login and screen, and closes the window.
    fireEvent.click(screen.getByRole('button', { name: 'Inspect' }));
    const again = await screen.findByRole('dialog', { name: 'Test #11' });
    await within(again).findByText('Open the page /login');
    fireEvent.click(within(again).getByRole('button', { name: 'Run again' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(startedAgain).toHaveLength(1);
    expect(startedAgain[0]).toMatchObject({ test_case_ids: [11], confirm_destructive: false, browser: 'chromium' });

    // Back returns to the Execution step of the same module.
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Test Execution' })).toBeTruthy());

    fireEvent.click(screen.getByRole('link', { name: 'Backend Testing' }));
    fireEvent.click(await screen.findByRole('link', { name: '3. Execution' }));
    expect(await screen.findByText('Tests without a batch')).toBeTruthy();
    expect(screen.queryByText('Test batch 2')).toBeNull();
  }, 15000);
});
