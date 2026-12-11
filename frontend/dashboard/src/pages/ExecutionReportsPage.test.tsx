import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import { App } from '../App';

describe('Test Execution Reports UI', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'qa@webtester.local');
    URL.createObjectURL = vi.fn(() => 'blob:mock-evidence-url');
    URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('lists execution reports, opens report detail, switches tabs, plays video, previews screenshots, and exports PDF/CSV', async () => {
    const mockReport = {
      summary: {
        execution_id: 701,
        project_id: 1,
        project_name: 'Shop Demo',
        website_url: 'https://shop.example.com',
        environment: 'staging',
        execution_type: 'frontend',
        start_time: '2026-12-08T10:00:00Z',
        end_time: '2026-12-08T10:00:12Z',
        total_duration_ms: 12000,
        overall_status: 'completed',
      },
      statistics: {
        total_test_cases: 2,
        executed_test_cases: 2,
        passed_tests: 1,
        failed_tests: 1,
        blocked_tests: 0,
        skipped_tests: 0,
        inconclusive_tests: 0,
        pass_percentage: 50,
        failure_percentage: 50,
      },
      test_case_results: [
        {
          test_result_id: 901,
          test_case_id: 11,
          test_code: 'FE-001',
          test_title: 'Home page loads',
          test_type: 'frontend',
          priority: 'P0',
          execution_status: 'passed',
          preconditions: ['Site reachable'],
          test_steps: [{ action: 'navigate', url: '/' }],
          expected_result: 'Homepage renders',
          actual_result: 'All assertions passed.',
          error_message: null,
          execution_duration_ms: 4200,
          related_target: '/',
          evidence: {
            screenshots: [
              {
                id: 301,
                artifact_type: 'screenshot',
                file_path: 'screenshots/run_701_result_901_final.png',
                mime_type: 'image/png',
                size_bytes: 20480,
                download_url: '/api/v1/evidence/301',
                created_at: '2026-12-08T10:00:05Z',
              },
            ],
            videos: [
              {
                id: 302,
                artifact_type: 'video',
                file_path: 'recordings/run_701_result_901.webm',
                mime_type: 'video/webm',
                size_bytes: 193800,
                download_url: '/api/v1/evidence/302',
                created_at: '2026-12-08T10:00:05Z',
              },
            ],
            traces: [
              {
                id: 303,
                artifact_type: 'trace',
                file_path: 'traces/run_701_result_901_trace.zip',
                mime_type: 'application/zip',
                size_bytes: 244666,
                download_url: '/api/v1/evidence/303',
                created_at: '2026-12-08T10:00:05Z',
              },
            ],
            console_logs: [],
            network_errors: [],
            api_request: null,
            api_response: null,
          },
        },
        {
          test_result_id: 902,
          test_case_id: 12,
          test_code: 'FE-002',
          test_title: 'Checkout form submit',
          test_type: 'frontend',
          priority: 'P1',
          execution_status: 'failed',
          preconditions: ['Cart non-empty'],
          test_steps: [{ action: 'click', selector: '#checkout' }],
          expected_result: 'Order confirmation shown',
          actual_result: 'HTTP 500 error banner',
          error_message: 'Console errors detected',
          execution_duration_ms: 7800,
          related_target: '/checkout',
          evidence: {
            screenshots: [],
            videos: [],
            traces: [],
            console_logs: ['Uncaught TypeError'],
            network_errors: [{ url: '/api/checkout', status: 500 }],
            api_request: null,
            api_response: null,
          },
        },
      ],
      bugs_and_failures: {
        failed_test_cases: [],
        confirmed_bugs: [
          {
            bug_id: 88,
            test_result_id: 902,
            test_case_id: 12,
            title: '[console_error] Checkout form submit',
            severity: 'high',
            classification: 'console_error',
            description: 'Checkout threw console error',
            expected_behavior: 'Order confirmation shown',
            actual_behavior: 'HTTP 500 error banner',
            failure_reason: 'Console errors detected',
            related_target: '/checkout',
            status: 'open',
          },
        ],
        suspected_failures: [
          {
            test_result_id: 903,
            test_case_id: 13,
            test_title: 'Payment gateway check',
            execution_status: 'blocked',
            expected_behavior: 'Gateway responds',
            actual_behavior: 'Timeout',
            failure_reason: 'Page.goto timeout',
            related_target: '/pay',
            note: 'Unconfirmed or blocked failure — requires triage before confirming as a bug.',
          },
        ],
      },
      generated_at: '2026-12-08T10:00:15Z',
    };

    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/api/v1/health')) {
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
              name: 'Shop Demo',
              base_url: 'https://shop.example.com',
              environment_type: 'staging',
            },
          ],
        } as Response;
      }
      if (url.includes('/execution-reports')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            {
              execution_id: 701,
              project_id: 1,
              project_name: 'Shop Demo',
              execution_type: 'frontend',
              overall_status: 'completed',
              total_test_cases: 2,
              passed_tests: 1,
              failed_tests: 1,
              blocked_tests: 0,
              pass_percentage: 50,
              confirmed_bugs_count: 1,
              start_time: '2026-12-08T10:00:00Z',
              end_time: '2026-12-08T10:00:12Z',
              total_duration_ms: 12000,
            },
          ],
        } as Response;
      }
      if (url.endsWith('/api/api/v1/runs/701/report')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => mockReport,
        } as Response;
      }
      if (url.endsWith('/api/api/v1/runs/701')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            id: 701,
            project_id: 1,
            module_type: 'frontend',
            browser: 'chromium',
            viewport_width: 1920,
            viewport_height: 1080,
            status: 'completed',
            total_tests: 2,
            passed_tests: 1,
            failed_tests: 1,
            error_tests: 0,
            created_at: '2026-12-08T10:00:00Z',
          }),
        } as Response;
      }
      if (url.includes('/report/export?') || url.includes('/api/v1/evidence/')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/octet-stream' }),
          blob: async () => new Blob(['mock'], { type: 'application/octet-stream' }),
        } as Response;
      }
      return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => [] } as Response;
    });

    render(
      <MemoryRouter initialEntries={['/execution-reports']}>
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Execution Reports' })).toBeTruthy();
      expect(screen.getByText('#701')).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: 'View Report' }));

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Execution Report #701/i })).toBeTruthy();
      expect(screen.getByText(/Pass rate: 50%/i)).toBeTruthy();
      expect(screen.getByRole('img', { name: 'Test result distribution chart' })).toBeTruthy();
    });

    // Test Results tab & detail view
    fireEvent.click(screen.getByRole('button', { name: /Test Results \(2\)/i }));
    await waitFor(() => {
      expect(screen.getByText('Home page loads')).toBeTruthy();
    });
    fireEvent.click(screen.getAllByRole('button', { name: 'Details' })[0]);
    expect(screen.getByText('Result Details — Home page loads')).toBeTruthy();

    // Bugs & Failures tab
    fireEvent.click(screen.getByRole('button', { name: /Bugs & Failures/i }));
    expect(screen.getByText('[console_error] Checkout form submit')).toBeTruthy();
    expect(screen.getByText('Payment gateway check')).toBeTruthy();

    // Evidence tab (video, screenshot preview modal, trace download)
    fireEvent.click(screen.getByRole('button', { name: 'Evidence' }));
    await waitFor(() => {
      expect(document.querySelector('video')).toBeTruthy();
      expect(screen.getByText('run_701_result_901_final.png')).toBeTruthy();
    });

    // PDF & CSV exports
    fireEvent.click(screen.getByRole('button', { name: 'Download PDF' }));
    fireEvent.click(screen.getByRole('button', { name: 'Export CSV' }));
    await waitFor(() => {
      const calledUrls = fetchMock.mock.calls.map((c) => String(c[0]));
      expect(calledUrls.some((u) => u.includes('format=pdf'))).toBe(true);
      expect(calledUrls.some((u) => u.includes('format=csv'))).toBe(true);
    });
  }, 15000);
});
