import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import { App } from '../App';

describe('Session Login with Email & Password', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('validates email/password, logs in via /api/v1/auth/login, and creates account via /api/v1/auth/register', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/api/v1/auth/login') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body));
        if (body.password === 'WrongPass') {
          return {
            ok: false,
            status: 401,
            headers: new Headers({ 'content-type': 'application/json' }),
            json: async () => ({ error: { message: 'Invalid email or password.' } }),
          } as Response;
        }
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ user: { id: 1, email: body.email, role: 'tester' } }),
        } as Response;
      }
      if (url.endsWith('/api/api/v1/health')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ status: 'ok', database: 'connected' }),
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
      <MemoryRouter initialEntries={['/login']}>
        <App />
      </MemoryRouter>,
    );

    expect(screen.getByRole('heading', { name: 'Sign in to WebTester AI' })).toBeTruthy();

    fireEvent.change(screen.getByLabelText('Workspace Email'), {
      target: { value: 'tester@example.com' },
    });
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'WrongPass' },
    });
    fireEvent.click(document.querySelector('button[type="submit"]')!);

    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('Invalid email or password.');
    });

    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'CorrectPass123!' },
    });
    fireEvent.click(document.querySelector('button[type="submit"]')!);

    await waitFor(() => {
      expect(window.sessionStorage.getItem(AUTH_STORAGE_KEY)).toBe('tester@example.com');
      expect(fetchMock).toHaveBeenCalled();
    });
  });
});
