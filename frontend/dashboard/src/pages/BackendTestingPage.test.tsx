import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

describe('Backend API Discovery Module', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('imports OpenAPI spec, lists endpoints, filters by method, and opens endpoint details', async () => {
    const endpoints = [
      {
        id: 1,
        project_id: 1,
        source: 'openapi',
        method: 'GET',
        path: '/users',
        full_url: 'https://api.example.com/users',
        summary: 'List users',
        auth_required: true,
        is_destructive: false,
        request_schema: {
          parameters: [{ name: 'limit', in: 'query', required: false }],
        },
        response_schema: { '200': { type: 'object' } },
        headers_template: null,
        discovered_at: '2026-12-08T10:00:00Z',
      },
      {
        id: 2,
        project_id: 1,
        source: 'openapi',
        method: 'POST',
        path: '/users',
        full_url: 'https://api.example.com/users',
        summary: 'Create user',
        auth_required: true,
        is_destructive: false,
        request_schema: {
          body: { type: 'object', properties: { email: { type: 'string' } } },
        },
        response_schema: { '201': { type: 'object' } },
        headers_template: null,
        discovered_at: '2026-12-08T10:00:00Z',
      },
    ];

    let imported = false;
    let captureRequest: Record<string, unknown> | null = null;
    const captureJob = (status: string) => ({
      id: 91,
      project_id: 1,
      user_id: 1,
      job_type: 'api_capture',
      status,
      progress_percent: status === 'running' ? 40 : 100,
      current_step: status === 'running' ? 'Opening page 2 (1 API(s) found)' : 'Failed',
      result_reference: null,
      error_details: status === 'running' ? null : 'The website could not be opened',
      created_at: '2026-12-08T10:00:00Z',
      updated_at: '2026-12-08T10:00:00Z',
    });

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
              name: 'API Project',
              base_url: 'https://api.example.com',
              api_base_url: 'https://api.example.com',
              swagger_url: null,
              allowed_domains: ['api.example.com'],
              environment_type: 'staging',
              target_verified: true,
              created_at: '2026-12-08T10:00:00Z',
              updated_at: '2026-12-08T10:00:00Z',
            },
          ],
        } as Response;
      }
      if (url.includes('/backend/discover/openapi') && method === 'POST') {
        imported = true;
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            project_id: 1,
            source: 'openapi',
            endpoints_discovered: 2,
            endpoints,
          }),
        } as Response;
      }
      if (url.includes('/jobs/capture-apis') && method === 'POST') {
        captureRequest = JSON.parse(String(init?.body));
        return {
          ok: true,
          status: 202,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => captureJob('running'),
        } as Response;
      }
      if (url.endsWith('/jobs/91')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => captureJob('failed'),
        } as Response;
      }
      if (url.includes('/backend/endpoints')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => (imported ? endpoints : []),
        } as Response;
      }
      return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => [] } as Response;
    });

    render(
      <MemoryRouter initialEntries={['/backend-testing']}>
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Login & APIs' })).toBeTruthy();
    });

    // The API login is managed on this page; website logins are not.
    expect(await screen.findByRole('button', { name: 'Save API Login' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Website Login' })).toBeNull();

    fireEvent.change(screen.getByLabelText('OpenAPI JSON or YAML Specification'), {
      target: { value: '{"openapi": "3.0.0", "paths": {}}' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Import OpenAPI' }));

    await waitFor(() => {
      expect(screen.getByText('List users')).toBeTruthy();
      expect(screen.getByText('Create user')).toBeTruthy();
    });

    // Filter by POST
    fireEvent.change(screen.getByLabelText('Filter by HTTP method'), {
      target: { value: 'POST' },
    });
    expect(screen.queryByText('List users')).toBeNull();
    expect(screen.getByText('Create user')).toBeTruthy();

    // Open Endpoint Details modal
    fireEvent.click(screen.getByRole('button', { name: 'Inspect' }));
    expect(screen.getByRole('dialog', { name: 'POST /users' })).toBeTruthy();
    expect(screen.getByText('Request Body Schema')).toBeTruthy();
    expect(screen.getByText('Response Schema')).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });

    // Capturing APIs is a background job: progress while it runs, and the reason if it fails.
    fireEvent.click(screen.getByRole('button', { name: 'Browser Network Capture' }));
    fireEvent.click(screen.getByRole('button', { name: 'Capture Network APIs' }));
    expect(await screen.findByText(/^API Capture #91 \(running\)/)).toBeTruthy();
    expect(screen.getByText('Capturing...')).toBeTruthy();
    expect(captureRequest).toMatchObject({ start_url: 'https://api.example.com' });
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('could not be opened'), {
      timeout: 8000,
    });
    expect(screen.getByRole('button', { name: 'Capture Network APIs' })).toBeTruthy();
  });
});
