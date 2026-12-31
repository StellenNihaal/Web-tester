import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from './api/client';
import App from './App';

describe('Authentication & Main Dashboard', () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('redirects unauthenticated users to /login and validates email input', async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <App />
      </MemoryRouter>,
    );

    expect(screen.getByRole('heading', { name: 'Sign in to WebTester AI' })).toBeTruthy();

    fireEvent.click(document.querySelector('button[type="submit"]')!);
    expect(screen.getByText('Email address is required.')).toBeTruthy();

    fireEvent.change(screen.getByLabelText('Workspace Email'), {
      target: { value: 'invalid-email' },
    });
    fireEvent.click(document.querySelector('button[type="submit"]')!);
    expect(screen.getByText('Enter a valid email address.')).toBeTruthy();
  });

  it('logs in, aggregates real API dashboard metrics, and logs out cleanly', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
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
            error: null,
          }),
        } as Response;
      }
      if (url.endsWith('/auth/login')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ user: { id: 1, email: 'tester@example.com', role: 'tester' } }),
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
              name: 'Demo Storefront',
              base_url: 'https://demo.example.com',
              environment_type: 'staging',
              target_verified: false,
              created_at: '2026-12-08T10:00:00Z',
              updated_at: '2026-12-08T10:30:00Z',
            },
          ],
        } as Response;
      }
      if (url.includes('/frontend/pages')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [{ id: 1 }, { id: 2 }, { id: 3 }],
        } as Response;
      }
      if (url.includes('/backend/endpoints')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [{ id: 1 }, { id: 2 }],
        } as Response;
      }
      if (url.includes('/test-cases')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            { id: 1, approval_status: 'approved' },
            { id: 2, approval_status: 'pending' },
          ],
        } as Response;
      }
      if (url.includes('/frontend/runs')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [
            {
              id: 11,
              project_id: 1,
              module_type: 'frontend',
              status: 'completed',
              total_tests: 4,
              passed_tests: 3,
              failed_tests: 1,
              error_tests: 0,
              created_at: '2026-12-08T10:25:00Z',
            },
          ],
        } as Response;
      }
      if (url.includes('/backend/runs')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [],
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
      <MemoryRouter initialEntries={['/dashboard']}>
        <App />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByLabelText('Workspace Email'), {
      target: { value: 'tester@example.com' },
    });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'CorrectPass123!' } });
    fireEvent.click(document.querySelector('button[type="submit"]')!);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Home' })).toBeTruthy();
      expect(screen.getByText('API Connected')).toBeTruthy();
      expect(screen.getAllByText('Demo Storefront').length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText('#11')).toBeTruthy();
      expect(screen.getByText('3 passed')).toBeTruthy();
      expect(screen.getByText('1 failed')).toBeTruthy();
    });

    // Logout
    fireEvent.click(screen.getByRole('button', { name: 'Account menu' }));
    fireEvent.click(screen.getByRole('button', { name: 'Logout' }));
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Sign in to WebTester AI' })).toBeTruthy();
    });
    expect(window.sessionStorage.getItem(AUTH_STORAGE_KEY)).toBeNull();
  });
});
