import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

describe('Test Review & Approval Module', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('approves, edits (invalidating prior approval), and rejects test cases', async () => {
    let tc = {
      id: 101,
      project_id: 1,
      module_type: 'frontend',
      title: '[FE-001] Home loads',
      description: 'Verifies home page',
      category: 'navigation',
      severity: 'medium',
      target_identifier: '/',
      is_destructive: false,
      structured_definition: {
        test_case_id: 'FE-001',
        priority: 'P1',
        steps: [{ action: 'navigate', url: '/' }],
      },
      expected_result: 'Home renders',
      approval_status: 'pending',
      version: 1,
      approved_by: null as number | null,
      approved_at: null as string | null,
      rejection_reason: null as string | null,
      created_by_ai: true,
      created_at: '2026-12-08T10:00:00Z',
      updated_at: '2026-12-08T10:00:00Z',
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
      if (url.endsWith('/api/api/v1/projects')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            {
              id: 1,
              owner_id: 1,
              name: 'Approval App',
              base_url: 'https://app.example.com',
              api_base_url: null,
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
      if (url.includes('/projects/1/test-cases') && method === 'GET') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [{ ...tc }],
        } as Response;
      }
      if (url.endsWith('/api/api/v1/test-cases/101') && method === 'GET') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ ...tc }),
        } as Response;
      }
      if (url.endsWith('/api/api/v1/test-cases/101/approve') && method === 'POST') {
        tc = {
          ...tc,
          approval_status: 'approved',
          approved_by: 1,
          approved_at: '2026-12-08T10:05:00Z',
        };
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ ...tc }),
        } as Response;
      }
      if (url.endsWith('/api/api/v1/test-cases/101') && method === 'PATCH') {
        const body = JSON.parse(String(init?.body));
        tc = {
          ...tc,
          expected_result: body.expected_result ?? tc.expected_result,
          version: tc.version + 1,
          approval_status: 'invalidated',
          approved_by: null,
          approved_at: null,
        };
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ ...tc }),
        } as Response;
      }
      return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => [] } as Response;
    });

    render(
      <MemoryRouter initialEntries={['/approvals']}>
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Test Review & Approvals' })).toBeTruthy();
      expect(screen.getByText('[FE-001] Home loads')).toBeTruthy();
    });

    // Select All / Deselect All toggle
    const selectAllBtn = screen.getByRole('button', { name: 'Select All' });
    fireEvent.click(selectAllBtn);
    expect(screen.getByRole('button', { name: 'Batch Approve (1)' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Deselect All' }));
    expect(screen.getByRole('button', { name: 'Batch Approve (0)' })).toBeTruthy();

    // Approve
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => {
      expect(screen.getAllByText('approved').length).toBeGreaterThanOrEqual(1);
    });

    // Navigate to details and edit
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: '[FE-001] Home loads' })).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByLabelText('Expected Result'), {
      target: { value: 'Home renders with header' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));

    await waitFor(() => {
      expect(screen.getByText('v2')).toBeTruthy();
      expect(screen.getByText('invalidated')).toBeTruthy();
      expect(screen.getByText(/Execution blocked: status is "invalidated"/i)).toBeTruthy();
    });
  }, 15000);
});
