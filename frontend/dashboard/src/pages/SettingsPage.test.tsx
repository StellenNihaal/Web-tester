import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

describe('Settings Module', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('switches across User Profile, Authentication Profiles, Environment Config, and Project Settings', async () => {
    const authProfiles: unknown[] = [];
    const patches: unknown[] = [];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';

      if (url.endsWith('/api/health')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            status: 'ok',
            app_name: 'Web Tester API',
            environment: 'development',
            database: 'connected',
          }),
        } as Response;
      }
      if (url.endsWith('/api/api/v1/projects') && method === 'GET') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            {
              id: 1,
              owner_id: 1,
              name: 'Settings Project',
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
      if (url.includes('/auth-profiles/backend') && method === 'POST') {
        const created = {
          id: 9,
          project_id: 1,
          name: 'Bearer QA',
          module_type: 'backend',
          auth_type: 'bearer',
          login_url: null,
          instructions: null,
          masked_credentials: { token: '********' },
          has_storage_state: false,
          is_active: true,
          created_at: '2026-12-08T10:05:00Z',
          updated_at: '2026-12-08T10:05:00Z',
        };
        authProfiles.push(created);
        return {
          ok: true,
          status: 201,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => created,
        } as Response;
      }
      if (url.includes('/auth-profiles') && method === 'GET') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [...authProfiles],
        } as Response;
      }
      if (url.endsWith('/api/api/v1/projects/1') && method === 'PATCH') {
        const body = JSON.parse(String(init?.body));
        patches.push(body);
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            id: 1,
            owner_id: 1,
            name: 'Settings Project',
            base_url: 'https://app.example.com',
            api_base_url: null,
            swagger_url: null,
            allowed_domains: ['app.example.com'],
            environment_type: 'staging',
            ...body,
            target_verified: true,
            created_at: '2026-12-08T10:00:00Z',
            updated_at: '2026-12-08T10:10:00Z',
          }),
        } as Response;
      }
      return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => [] } as Response;
    });

    render(
      <MemoryRouter initialEntries={['/settings']}>
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Settings' })).toBeTruthy();
      expect(screen.getAllByText('tester@example.com').length).toBeGreaterThanOrEqual(1);
    });

    // Authentication Profiles tab
    fireEvent.click(screen.getByRole('button', { name: 'Authentication Profiles' }));
    fireEvent.click(screen.getByRole('button', { name: 'API Login' }));
    fireEvent.change(screen.getByLabelText('Profile Name'), { target: { value: 'Bearer QA' } });
    fireEvent.change(screen.getByLabelText('Bearer Token'), { target: { value: 'secret-123' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save API Login' }));

    await waitFor(() => {
      expect(screen.getByText('Bearer QA')).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Automatic Test Account' }));
    fireEvent.change(screen.getByLabelText('Test Inbox'), { target: { value: 'not an email' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Test Inbox' }));
    expect(screen.getByRole('alert').textContent).toContain('valid email');
    expect(patches).toEqual([]);
    fireEvent.change(screen.getByLabelText('Test Inbox'), { target: { value: 'qa@example.com' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Test Inbox' }));
    await waitFor(() => expect(patches).toEqual([{ signup_email: 'qa@example.com' }]));
    await waitFor(() => expect(screen.getByText('Test inbox saved')).toBeTruthy());

    // Environment Configuration tab
    fireEvent.click(screen.getByRole('button', { name: 'Environment Configuration' }));
    expect(screen.getByText('Web Tester API')).toBeTruthy();
    expect(screen.getByText('development')).toBeTruthy();

    // Project Settings tab
    fireEvent.click(screen.getByRole('button', { name: 'Project Settings' }));
    fireEvent.change(screen.getByLabelText('Project Name'), {
      target: { value: 'Updated Settings Project' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save Project Settings' }));

    await waitFor(() => {
      expect(screen.getByText('Project settings updated')).toBeTruthy();
    });
  }, 15000);
});
