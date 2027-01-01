import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

const json = (body: unknown, status = 200) =>
  ({ ok: status < 400, status, headers: new Headers({ 'content-type': 'application/json' }), json: async () => body }) as Response;
const project = (id: number, name: string) => ({
  id, name, owner_id: 1, base_url: `https://${name.toLowerCase()}.example.com`, api_base_url: null, swagger_url: null, allowed_domains: [],
  environment_type: 'staging', target_verified: true, created_at: '2026-12-08T10:00:00Z', updated_at: '2026-12-08T10:00:00Z',
});

let sent: { path: string; method: string; body: unknown }[];
let passwordAnswer: Response;
let components: Record<string, string>;
let serverDown: boolean;

function open(address = '/settings') {
  render(
    <MemoryRouter initialEntries={[address]}>
      <App />
    </MemoryRouter>,
  );
}
const section = (name: string) => within(screen.getByRole('navigation', { name: 'Settings sections' })).getByRole('button', { name });

describe('App settings', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    window.localStorage.clear();
    sent = [];
    serverDown = false;
    passwordAnswer = json({ user: { email: 'tester@example.com' } });
    components = { database: 'connected', redis: 'connected', celery: 'connected', playwright: 'available', storage: 'writable' };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const path = String(input);
      const method = init?.method ?? 'GET';
      if (method !== 'GET') sent.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (path.endsWith('/auth/me')) return json({ id: 1, email: 'tester@example.com', role: 'tester', full_name: method === 'PATCH' ? 'Robin Example' : 'Robin' });
      if (path.endsWith('/auth/password')) return passwordAnswer;
      if (path.endsWith('/api/health')) {
        if (serverDown) throw new TypeError('Failed to fetch');
        return json({ status: 'ok', app_name: 'Web Tester API', environment: 'development', database: 'connected', components });
      }
      if (path.endsWith('/ai/models')) {
        return json({
          automatic: ['Google'],
          models: [
            { id: 'gemini:a', provider: 'Google', label: 'Gemini 4', hint: '', available: true },
            { id: 'openai:b', provider: 'OpenAI', label: 'GPT-6', hint: "Needs OPENAI_API_KEY in the server's .env file", available: false },
          ],
        });
      }
      if (path.endsWith('/api/v1/projects')) return json([project(2, 'Shop'), project(1, 'Blog')]);
      return json([]);
    });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  it('changes the name, and the sidebar shows it right away', async () => {
    open();
    await waitFor(() => expect(screen.getByLabelText<HTMLInputElement>('Name').value).toBe('Robin'));
    expect(screen.queryByText('Environment Configuration')).toBeNull();
    expect(screen.queryByText('Authentication Profiles')).toBeNull();
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: ' Robin Example ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Name' }));
    await waitFor(() => expect(within(screen.getByRole('button', { name: 'Account menu' })).getByText('Robin Example')).toBeTruthy());
    expect(sent).toEqual([{ path: '/api/api/v1/auth/me', method: 'PATCH', body: { full_name: 'Robin Example' } }]);
  });

  it('changes the password only when both new ones are the same, and stays signed in when the server refuses', async () => {
    open();
    const fill = (current: string, next: string, again: string) => {
      fireEvent.change(screen.getByLabelText('Current Password'), { target: { value: current } });
      fireEvent.change(screen.getByLabelText('New Password'), { target: { value: next } });
      fireEvent.change(screen.getByLabelText('Repeat New Password'), { target: { value: again } });
      fireEvent.click(screen.getByRole('button', { name: 'Change Password' }));
    };
    fill('old-password', 'tiny', 'tiny');
    expect(screen.getByRole('alert').textContent).toContain('at least 8');
    fill('old-password', 'new-password-1', 'new-password-2');
    expect(screen.getByRole('alert').textContent).toContain('not the same');
    expect(sent).toEqual([]);

    passwordAnswer = json({ error: { code: 'HTTP_ERROR', message: 'The current password is not correct.' } }, 400);
    fill('old-password', 'new-password-1', 'new-password-1');
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('not correct'));
    expect(screen.getByRole('heading', { name: 'Settings' })).toBeTruthy();

    passwordAnswer = json({ user: { email: 'tester@example.com' } });
    fireEvent.click(screen.getByRole('button', { name: 'Change Password' }));
    await waitFor(() => expect(screen.getByText('Password changed')).toBeTruthy());
    expect(sent[1].body).toEqual({ current_password: 'old-password', new_password: 'new-password-1' });
    expect(screen.getByLabelText<HTMLInputElement>('Current Password').value).toBe('');
  });

  it('switches the look', () => {
    open();
    fireEvent.click(section('Appearance'));
    fireEvent.click(screen.getByRole('radio', { name: 'Glass' }));
    expect(document.documentElement.dataset.theme).toBe('glass');
  });

  it('says which AI services are connected', async () => {
    open('/settings?section=models');
    const services = await screen.findByRole('region', { name: 'AI services' });
    expect(within(services).getAllByText(/^(Connected|Needs key)$/).map((b) => b.textContent)).toEqual(['Connected', 'Needs key']);
    expect(within(services).getByText(/OPENAI_API_KEY/)).toBeTruthy();
  });

  it('leads to the settings of each project', async () => {
    open('/settings?section=projects');
    const links = await screen.findByRole('navigation', { name: 'Settings of Shop' });
    expect(within(links).getAllByRole('link').map((l) => l.textContent)).toEqual(['General', 'Environment', 'Run Behavior', 'Test Files', 'GitHub Action']);
    expect(within(links).getByRole('link', { name: 'Environment' }).getAttribute('href')).toBe('/?project=2&tab=environment');
  });

  it('shows what does not work, and checks again', async () => {
    components = { ...components, redis: 'unavailable', celery: 'no_workers_or_unavailable' };
    open('/settings?section=status');
    const states = async () => within(await screen.findByRole('region', { name: 'System Status' })).getAllByText(/^(Working|Not working)$/).map((b) => b.textContent);
    expect(await states()).toEqual(['Working', 'Not working', 'Not working', 'Working', 'Working']);
    expect(screen.getByText(/worker is not running/)).toBeTruthy();
    components = { ...components, redis: 'connected', celery: 'connected' };
    fireEvent.click(screen.getByRole('button', { name: 'Check Again' }));
    await waitFor(async () => expect(await states()).toEqual(Array(5).fill('Working')));
    serverDown = true;
    fireEvent.click(screen.getByRole('button', { name: 'Check Again' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('does not answer'));
  });
});
