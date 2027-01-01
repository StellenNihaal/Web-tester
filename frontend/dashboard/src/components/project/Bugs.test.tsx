import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../../api/client';
import type { BugReportRecord } from '../../api/reportsApi';
import { BugDetail } from './BugDetail';
import { BugList } from './BugList';
import { renderPanel, testProject } from './renderPanel';

describe('Bugs tab', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-evidence');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('lists bug reports, updates status, and displays authorized evidence & AI explanation', async () => {
    let report: BugReportRecord = {
      id: 701,
      project_id: 1,
      test_result_id: 90,
      module_type: 'frontend',
      title: '[console_error] Broken checkout',
      severity: 'high',
      route_or_endpoint: '/checkout',
      expected_result: 'Zero console errors',
      actual_result: 'Console error detected',
      details_json: {
        classification: 'console_error',
        route: '/checkout',
        screenshot_artifact_id: 12,
        video_artifact_id: 13,
        trace_artifact_id: 14,
        console_errors: ['TypeError: cannot read property price'],
      },
      status: 'open',
      created_at: '2026-12-08T10:10:00Z',
    };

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
      if (url.includes('/reports/export')) return new Response('file');
      if (url.includes('/projects/1/reports') && method === 'GET') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [{ ...report }],
        } as Response;
      }
      if (url.endsWith('/api/api/v1/reports/701') && method === 'GET') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ ...report }),
        } as Response;
      }
      if (url.endsWith('/api/api/v1/reports/701') && method === 'PATCH') {
        const body = JSON.parse(String(init?.body));
        report = { ...report, status: body.status };
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ ...report }),
        } as Response;
      }
      if (url.endsWith('/api/api/v1/reports/701/explain') && method === 'POST') {
        report = {
          ...report,
          details_json: {
            ...report.details_json,
            ai_assisted_explanation: 'Likely null cart object in checkout.',
          },
        };
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ ...report }),
        } as Response;
      }
      if (url.includes('/api/v1/evidence/')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'image/png' }),
          blob: async () => new Blob(['fake-binary'], { type: 'image/png' }),
        } as Response;
      }
      return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => [] } as Response;
    });

    const onOpen = vi.fn();
    const list = renderPanel(<BugList project={testProject()} onOpen={onOpen} />);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: 'Bugs' })).toBeTruthy();
        expect(screen.getByText('Broken checkout')).toBeTruthy();
      },
      { timeout: 4000 },
    );

    // Update status
    fireEvent.change(screen.getByLabelText('Status for bug 701'), {
      target: { value: 'acknowledged' },
    });
    await waitFor(() => {
      expect((screen.getByLabelText('Status for bug 701') as HTMLSelectElement).value).toBe('acknowledged');
    });

    // Both kinds are listed, and only the chosen one when it is narrowed down.
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'backend' } });
    expect(screen.queryByText('Broken checkout')).toBeNull();
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'frontend' } });
    fireEvent.click(screen.getByRole('button', { name: 'Export Excel' }));
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.map((c) => String(c[0]))).toContainEqual(expect.stringContaining('/reports/export?format=xlsx&module_type=frontend')));

    fireEvent.click(screen.getByRole('button', { name: 'Inspect' }));
    expect(onOpen).toHaveBeenCalledWith(701);
    list.unmount();
    const onBack = vi.fn();
    renderPanel(<BugDetail bugId={701} onBack={onBack} />);
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Broken checkout' })).toBeTruthy();
      expect(screen.getByAltText('Failure screenshot for bug 701')).toBeTruthy();
      expect(screen.getByRole('button', { name: 'Download Trace (.zip)' })).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: 'AI Explanation' }));
    await waitFor(() => {
      expect(screen.getAllByText(/Likely null cart object in checkout/i).length).toBeGreaterThanOrEqual(1);
    });
    fireEvent.click(screen.getByRole('button', { name: 'All Bugs' }));
    expect(onBack).toHaveBeenCalled();
  }, 15000);
});
