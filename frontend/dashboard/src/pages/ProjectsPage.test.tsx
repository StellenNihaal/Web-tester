import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

describe('Projects Module', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('lists projects, filters by search/environment, validates create form, and creates/deletes', async () => {
    const projects = [
      {
        id: 1,
        owner_id: 1,
        name: 'Storefront Staging',
        base_url: 'https://staging.store.com',
        api_base_url: null,
        swagger_url: null,
        allowed_domains: ['staging.store.com'],
        environment_type: 'staging',
        target_verified: true,
        created_at: '2026-12-08T10:00:00Z',
        updated_at: '2026-12-08T10:00:00Z',
      },
      {
        id: 2,
        owner_id: 1,
        name: 'Admin QA',
        base_url: 'https://qa.admin.com',
        api_base_url: null,
        swagger_url: null,
        allowed_domains: ['qa.admin.com'],
        environment_type: 'qa',
        target_verified: false,
        created_at: '2026-12-08T10:00:00Z',
        updated_at: '2026-12-08T10:00:00Z',
      },
    ];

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

      if (url.endsWith('/projects/list-facts')) {
        const facts = { last_activity: '2026-12-20T10:00:00Z', has_api: false, github_action: false, creator: 'Robin Example', is_shared: false, may_delete: true };
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            { ...facts, project_id: 1, latest: { passed: 0, failed: 26, blocked: 4 } },
            { ...facts, project_id: 2, latest: { passed: 0, failed: 0, blocked: 0 }, github_action: true, has_api: true, is_shared: true },
          ],
        } as Response;
      }

      if (url.endsWith('/api/api/v1/projects') && method === 'GET') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [...projects],
        } as Response;
      }

      if (url.endsWith('/api/api/v1/projects') && method === 'POST') {
        const body = JSON.parse(String(init?.body));
        const created = {
          id: 3,
          owner_id: 1,
          ...body,
          allowed_domains: body.allowed_domains || ['new.example.com'],
          target_verified: false,
          created_at: '2026-12-08T11:00:00Z',
          updated_at: '2026-12-08T11:00:00Z',
        };
        projects.push(created);
        return {
          ok: true,
          status: 201,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => created,
        } as Response;
      }

      if (url.endsWith('/api/api/v1/projects/2') && method === 'DELETE') {
        const idx = projects.findIndex((p) => p.id === 2);
        if (idx >= 0) projects.splice(idx, 1);
        return { ok: true, status: 204, headers: new Headers() } as Response;
      }

      return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => [] } as Response;
    });

    render(
      <MemoryRouter initialEntries={['/projects']}>
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(within(screen.getByRole('main')).getByText('Storefront Staging')).toBeTruthy();
      expect(within(screen.getByRole('main')).getByText('Admin QA')).toBeTruthy();
    });

    // Filter by search
    fireEvent.change(screen.getByLabelText('Search projects'), { target: { value: 'Admin' } });
    expect(within(screen.getByRole('main')).queryByText('Storefront Staging')).toBeNull();
    expect(within(screen.getByRole('main')).getByText('Admin QA')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Search projects'), { target: { value: '' } });

    // What the server knows about each project
    const main = within(screen.getByRole('main'));
    const row = (name: string) => within(main.getByText(name).closest('tr')!);
    expect(row('Storefront Staging').getByLabelText('26 failed')).toBeTruthy();
    expect(row('Storefront Staging').getByLabelText('4 blocked')).toBeTruthy();
    expect(row('Storefront Staging').getByText('Web Portal')).toBeTruthy();
    expect(row('Storefront Staging').queryByText('Backend')).toBeNull();
    expect(row('Admin QA').getByText('Not run yet')).toBeTruthy();
    expect(row('Admin QA').getByText('Backend')).toBeTruthy();
    expect(row('Admin QA').getByLabelText('Shared with you')).toBeTruthy();
    expect(row('Admin QA').getByLabelText('Robin Example').textContent).toBe('RE');

    // By source, and sorted by name
    fireEvent.click(main.getByRole('button', { name: 'GitHub Action' }));
    expect(main.queryByText('Storefront Staging')).toBeNull();
    fireEvent.click(main.getByRole('button', { name: 'All' }));
    const names = () => main.getAllByRole('row').slice(1).map((r) => r.querySelector('button')!.textContent);
    fireEvent.click(main.getByRole('button', { name: 'Project Name' }));
    expect(names()).toEqual(['Admin QA', 'Storefront Staging']);
    fireEvent.click(main.getByRole('button', { name: 'Project Name' }));
    expect(names()).toEqual(['Storefront Staging', 'Admin QA']);

    // Open New Project modal and check validation
    fireEvent.click(screen.getByRole('button', { name: 'New Project' }));
    fireEvent.click(screen.getByRole('button', { name: 'Create Project' }));
    expect(screen.getByText('Project name is required.')).toBeTruthy();
    expect(screen.getByText('Website URL is required.')).toBeTruthy();

    // Fill valid project and submit
    fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'New App' } });
    fireEvent.change(screen.getByLabelText('Website URL'), {
      target: { value: 'https://new.example.com' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create Project' }));

    await waitFor(() => {
      expect(screen.getByText('New App')).toBeTruthy();
    });

    // Delete with confirmation
    fireEvent.click(screen.getByRole('button', { name: 'Actions for Admin QA' }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(screen.getByRole('dialog', { name: 'Delete Project' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Delete Project' }));

    await waitFor(() => {
      expect(within(screen.getByRole('main')).queryByText('Admin QA')).toBeNull();
    });
  }, 15000);
});
