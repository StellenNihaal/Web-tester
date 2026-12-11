import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

describe('Frontend Website Discovery Module', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('loads project config, runs discovery, displays discovered pages, and opens page details', async () => {
    const discoveredPages = [
      {
        id: 10,
        project_id: 1,
        url: 'https://staging.example.com/login',
        route_path: '/login',
        title: 'Sign In',
        requires_auth: true,
        http_status: 200,
        interactive_elements: {
          forms: [
            {
              index: 0,
              id: 'login-form',
              name: null,
              action: '/login',
              method: 'post',
              fields: [
                { tag: 'input', type: 'email', name: 'email', id: null, placeholder: null, required: true, aria_label: null },
              ],
            },
          ],
          buttons: [{ tag: 'button', type: 'submit', id: null, name: null, text: 'Submit Login', aria_label: null, disabled: false }],
        },
        navigation_links: ['https://staging.example.com/'],
        discovered_at: '2026-12-08T10:30:00Z',
      },
    ];

    let currentPages: unknown[] = [];
    let crawlJobState: 'none' | 'running' | 'completed' = 'none';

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
              name: 'Staging App',
              base_url: 'https://staging.example.com',
              api_base_url: null,
              swagger_url: null,
              allowed_domains: ['staging.example.com'],
              environment_type: 'staging',
              target_verified: true,
              created_at: '2026-12-08T10:00:00Z',
              updated_at: '2026-12-08T10:00:00Z',
            },
          ],
        } as Response;
      }
      if (url.includes('/frontend/pages')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => currentPages,
        } as Response;
      }
      if (url.includes('/auth-profiles')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [{ id: 5, name: 'Admin Login', auth_type: 'form_login', login_url: 'https://staging.example.com/login' }],
        } as Response;
      }
      if (url.includes('/jobs/discover') && method === 'POST') {
        currentPages = discoveredPages;
        crawlJobState = 'running';
        return {
          ok: true,
          status: 202,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            id: 77,
            project_id: 1,
            user_id: 1,
            job_type: 'website_crawl',
            status: 'queued',
            progress_percent: 0,
            current_step: 'Queued',
            created_at: '2026-12-08T10:30:00Z',
            updated_at: '2026-12-08T10:30:00Z',
          }),
        } as Response;
      }
      if (url.endsWith('/api/api/v1/jobs/active')) {
        if (crawlJobState === 'running') {
          crawlJobState = 'completed';
          return {
            ok: true,
            status: 200,
            headers: new Headers({ 'content-type': 'application/json' }),
            json: async () => [],
          } as Response;
        }
        return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => [] } as Response;
      }
      if (url.endsWith('/api/api/v1/jobs/77')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            id: 77,
            project_id: 1,
            user_id: 1,
            job_type: 'website_crawl',
            status: 'completed',
            progress_percent: 100,
            current_step: 'Discovered 1 page(s)',
            result_reference: { pages_discovered: 1 },
            created_at: '2026-12-08T10:30:00Z',
            updated_at: '2026-12-08T10:30:05Z',
          }),
        } as Response;
      }
      return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => [] } as Response;
    });

    render(
      <MemoryRouter initialEntries={['/frontend-testing']}>
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Frontend Website Discovery' })).toBeTruthy();
      expect((screen.getByLabelText('Website URL') as HTMLInputElement).value).toBe('https://staging.example.com');
    });

    fireEvent.click(screen.getByRole('button', { name: 'Start Discovery' }));

    await waitFor(
      () => {
        expect(screen.getByText('/login')).toBeTruthy();
        expect(screen.getByText('Sign In')).toBeTruthy();
        expect(screen.getByText('Discovery History')).toBeTruthy();
      },
      { timeout: 4000 },
    );

    // Open Page Details modal
    fireEvent.click(screen.getByRole('button', { name: 'Inspect' }));
    expect(screen.getByRole('dialog', { name: 'Sign In' })).toBeTruthy();
    expect(screen.getByText('Submit Login')).toBeTruthy();
  });
});
