import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from './api/client';
import App from './App';
import { savedTheme } from './theme';

describe('Look of the dashboard', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(globalThis, 'fetch').mockImplementation(
      async (input) =>
        ({
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => (String(input).endsWith('/ai/models') ? { models: [], automatic: [] } : []),
        }) as Response,
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it('starts in Studio, switches to any look from the Look menu, and remembers it', async () => {
    expect(savedTheme()).toBe('studio');
    render(
      <MemoryRouter initialEntries={['/']}>
        <App />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Account menu' }));
    const look = (await screen.findByRole('combobox', { name: 'Look' })) as HTMLSelectElement;
    expect(look.value).toBe('studio');
    for (const name of ['classic', 'indigo', 'glass', 'soft', 'studio'] as const) {
      fireEvent.change(look, { target: { value: name } });
      expect(document.documentElement.dataset.theme).toBe(name);
      expect(savedTheme()).toBe(name);
      expect(look.value).toBe(name);
    }
  });
});
