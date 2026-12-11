import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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

  it('lists only approved tests, runs frontend & backend separately, and opens run details', async () => {
    const feRuns: unknown[] = [];
    const beRuns: unknown[] = [];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';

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
      if (url.includes('module_type=frontend') && url.includes('approval_status=approved')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            {
              id: 11,
              project_id: 1,
              module_type: 'frontend',
              title: 'Home loads',
              target_identifier: '/',
              structured_definition: { test_case_id: 'FE-001', priority: 'P0' },
              approval_status: 'approved',
              version: 1,
            },
          ],
        } as Response;
      }
      if (url.includes('module_type=backend') && url.includes('approval_status=approved')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            {
              id: 21,
              project_id: 1,
              module_type: 'backend',
              title: 'Get users',
              target_identifier: 'GET /users',
              structured_definition: { test_case_id: 'BE-001', priority: 'P1' },
              approval_status: 'approved',
              version: 1,
            },
          ],
        } as Response;
      }
      if (url.includes('/frontend/runs') && method === 'POST') {
        const run = {
          id: 501,
          project_id: 1,
          module_type: 'frontend',
          status: 'completed',
          total_tests: 1,
          passed_tests: 1,
          failed_tests: 0,
          error_tests: 0,
          created_at: '2026-12-08T10:05:00Z',
        };
        feRuns.push(run);
        return {
          ok: true,
          status: 201,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => run,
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
          json: async () => [
            {
              id: 900,
              test_run_id: 501,
              test_case_id: 11,
              status: 'passed',
              duration_ms: 340,
              actual_result: 'All assertions passed.',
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
      return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => [] } as Response;
    });

    render(
      <MemoryRouter initialEntries={['/executions']}>
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Test Execution' })).toBeTruthy();
      expect(screen.getByText('FE-001 — Home loads')).toBeTruthy();
      expect(screen.getByText('BE-001 — Get users')).toBeTruthy();
    });

    fireEvent.click(screen.getByLabelText(/FE-001 — Home loads/));
    fireEvent.click(screen.getByRole('button', { name: 'Run Frontend (1)' }));

    await waitFor(() => {
      expect(screen.getByText('#501')).toBeTruthy();
      expect(screen.getByText('completed')).toBeTruthy();
    });

    // Open Execution Details page and verify video, screenshot, and trace viewer
    fireEvent.click(screen.getByRole('button', { name: 'Details' }));
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Execution Run #501' })).toBeTruthy();
      expect(screen.getByText('All assertions passed.')).toBeTruthy();
      expect(screen.getByText('Recorded Evidence — Test Case #11')).toBeTruthy();
      expect(screen.getByRole('button', { name: /Download Trace/i })).toBeTruthy();
      expect(screen.getByText('run_501_result_900_step_01_click.png')).toBeTruthy();
      expect(document.querySelector('video')).toBeTruthy();
    });
  }, 15000);
});
