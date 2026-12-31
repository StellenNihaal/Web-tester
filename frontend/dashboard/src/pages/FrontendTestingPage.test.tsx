import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
      {
        id: 11,
        project_id: 1,
        url: 'https://staging.example.com/orders',
        route_path: '/orders',
        title: 'Orders',
        requires_auth: true,
        http_status: 200,
        interactive_elements: { access: 'authenticated' },
        navigation_links: [],
        discovered_at: '2026-12-08T10:30:00Z',
      },
    ];

    let currentPages: unknown[] = [];
    let crawlRequest: Record<string, unknown> = {};
    let savedLogins = 0;
    const logins = [
      { id: 5, name: 'Admin Login', module_type: 'frontend', auth_type: 'form_login', login_url: 'https://staging.example.com/login' },
      { id: 6, name: 'API Token', module_type: 'backend', auth_type: 'bearer', login_url: null },
    ];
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
      if (url.endsWith('/auth-profiles/frontend') && method === 'POST') {
        savedLogins += 1;
        const created = { ...logins[0], id: 8, name: JSON.parse(String(init?.body)).name };
        logins.push(created);
        return {
          ok: true,
          status: 201,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => created,
        } as Response;
      }
      if (url.endsWith('/projects/1/live-login')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ id: 'x', state: 'saved', message: 'Logged in to https://shop.com/account', url: '', signed_in: true, version: 1, width: 1280, height: 800, picture: null }),
        } as Response;
      }
      if (url.includes('/auth-profiles')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [...logins],
        } as Response;
      }
      if (url.includes('/jobs/discover') && method === 'POST') {
        currentPages = discoveredPages;
        crawlRequest = JSON.parse(String(init?.body));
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
      if (url.includes('/projects/1/jobs?') && crawlJobState !== 'none') {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            {
              id: 77,
              project_id: 1,
              job_type: 'website_crawl',
              status: 'completed',
              progress_percent: 100,
              current_step: 'Discovered 1 page(s)',
              result_reference: {
                pages_discovered: 1,
                authentication: { status: 'login_failed', message: 'Wrong password.', signed_in_pages: 0 },
              },
              created_at: '2026-12-08T10:30:00Z',
              updated_at: '2026-12-08T10:30:05Z',
            },
          ],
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
      expect(screen.getByRole('heading', { name: 'Login & Crawl' })).toBeTruthy();
      expect((screen.getByLabelText('Website URL') as HTMLInputElement).value).toBe('https://staging.example.com');
    });

    // The frontend login is managed on this page; API logins are not shown here.
    // It is folded away because a login is saved.
    const loginCard = await screen.findByRole('button', { name: /^Website login.*Saved: Admin Login/ });
    expect(loginCard.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(loginCard);
    expect(screen.queryByRole('button', { name: 'API Login' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Automatic Test Account' })).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Profile Name'), { target: { value: 'QA User' } });
    fireEvent.change(screen.getByLabelText('Login URL'), {
      target: { value: 'https://staging.example.com/login' },
    });
    fireEvent.change(screen.getByLabelText('Username / Email'), { target: { value: 'qa@example.com' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret-123' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Login' }));
    await waitFor(() =>
      expect(screen.getByRole('option', { name: 'QA User (form_login)' })).toBeTruthy(),
    );
    expect(screen.queryByText('API Token')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Start Discovery' }));

    await waitFor(
      () => {
        expect(screen.getByText('/login')).toBeTruthy();
        expect(screen.getByText('Sign In')).toBeTruthy();
        expect(screen.getByText('Discovery History')).toBeTruthy();
      },
      { timeout: 4000 },
    );

    expect(crawlRequest).toMatchObject({
      auth_mode: 'auto',
      auth_profile_id: null,
      confirm_production_signup: false,
      generate_tests: true,
      auto_limits: true,
    });
    expect(crawlRequest).not.toHaveProperty('max_pages');
    await waitFor(() => expect(screen.getByText(/Wrong password\./)).toBeTruthy(), { timeout: 4000 });

    // The crawler decides where to stop, unless the user wants to set the limits.
    expect(screen.queryByLabelText(/Max Pages/)).toBeNull();
    fireEvent.change(screen.getByLabelText('How much to crawl'), { target: { value: 'manual' } });
    fireEvent.change(screen.getByLabelText(/Max Pages/), { target: { value: '45' } });

    // A chosen login is sent along; "None" turns signing in off.
    fireEvent.change(screen.getByLabelText('Login'), { target: { value: '5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Start Discovery' }));
    await waitFor(() => expect(crawlRequest).toMatchObject({ auth_mode: 'auto', auth_profile_id: 5 }));
    expect(crawlRequest).toMatchObject({ auto_limits: false, max_depth: 2, max_pages: 45, timeout_ms: 15000 });

    // A login that is typed but not saved is saved first and used, instead of being ignored.
    fireEvent.change(screen.getByLabelText('Username / Email'), { target: { value: 'new@example.com' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret-456' } });
    const start = await screen.findByRole('button', { name: 'Start Discovery' }, { timeout: 8000 });
    fireEvent.click(screen.getByRole('button', { name: 'Save Login' }));
    fireEvent.click(start);
    await waitFor(() => expect(crawlRequest).toMatchObject({ auth_mode: 'auto', auth_profile_id: 8 }));
    expect(savedLogins).toBe(2); // pressing Save and Start together does not save it twice

    // An incomplete one stops the crawl, so it never silently runs without the login.
    crawlRequest = {};
    fireEvent.change(screen.getByLabelText('Username / Email'), { target: { value: 'half@example.com' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Start Discovery' }, { timeout: 8000 }));
    expect((await screen.findAllByText('Login URL, username, and password are required.')).length).toBeGreaterThan(0);
    expect(crawlRequest).toEqual({});

    // A login page opens for everyone; only pages behind the login are marked.
    const access = screen.getByRole('group', { name: 'Access' });
    fireEvent.click(within(access).getByRole('button', { name: 'Needs login (1)' }));
    expect(screen.getByText('/orders')).toBeTruthy();
    expect(screen.queryByText('/login')).toBeNull();
    fireEvent.click(within(access).getByRole('button', { name: 'Public (1)' }));
    expect(screen.getByText('/login')).toBeTruthy();
    expect(screen.queryByText('/orders')).toBeNull();

    // Behind a CAPTCHA a person logs in, in a window of its own.
    fireEvent.click(screen.getAllByRole('button', { name: 'Open Live Browser' })[0]);
    expect(await screen.findByText('Login captured')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));

    // Open Page Details modal
    fireEvent.click(screen.getByRole('button', { name: 'Inspect' }));
    expect(screen.getByRole('dialog', { name: 'Sign In' })).toBeTruthy();
    expect(screen.getByText('Submit Login')).toBeTruthy();
  }, 30_000);
});
