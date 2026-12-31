import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

function json(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => body,
  } as Response;
}

function project(id: number, name: string, environment: string) {
  return {
    id,
    owner_id: 1,
    name,
    base_url: `https://site${id}.example.com`,
    api_base_url: null,
    swagger_url: null,
    allowed_domains: [`site${id}.example.com`],
    environment_type: environment,
    target_verified: true,
    created_at: '2026-12-08T10:00:00Z',
    updated_at: '2026-12-08T10:00:00Z',
  };
}

function Address() {
  const { pathname, search } = useLocation();
  return <output data-testid="address">{pathname + search}</output>;
}

function open(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
      <Address />
    </MemoryRouter>,
  );
}

const address = () => screen.getByTestId('address').textContent;
const chosenProject = () => (screen.getByLabelText('Project') as HTMLSelectElement).value;

describe('Testing modules', () => {
  let requests: string[];

  beforeEach(() => {
    requests = [];
    window.sessionStorage.clear(); // a page of the last test may have written while it was closing
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      requests.push(url);
      if (url.endsWith('/api/health')) return json({ status: 'ok', database: 'connected' });
      if (url.endsWith('/api/api/v1/projects')) {
        return json([project(1, 'Shop', 'staging'), project(2, 'Clinic', 'production')]);
      }
      return json([]);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('shows the pages of the open project in the sidebar, and those of all projects elsewhere', async () => {
    open('/frontend-testing');
    const sidebar = screen.getByRole('navigation', { name: 'Sidebar Navigation' });
    await within(sidebar).findByText('Shop');
    expect(within(sidebar).getAllByRole('link').map((l) => l.textContent)).toEqual([
      'Shop', 'Sources', 'Test Cases', 'Test Runs', 'Insights', 'New Session',
    ]);
    // Settings has a menu of its own, for the same project.
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Settings' }));
    expect(within(sidebar).getAllByRole('link').map((l) => l.textContent)).toEqual([
      'General', 'Environment', 'Run Behavior', 'Test Files', 'GitHub Action', 'Test Schedules', 'Code Analysis', 'SEO Testing', 'App Settings',
    ]);
    fireEvent.click(within(sidebar).getByRole('link', { name: 'App Settings' }));
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeTruthy();
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Back to the project' }));
    fireEvent.click(within(sidebar).getByRole('link', { name: 'Back to all projects' }));
    expect(within(sidebar).getAllByRole('link').map((l) => l.textContent)).toEqual([
      'Home', 'All Projects', 'Test Schedules', 'Settings', 'New Project', 'Shop', 'Clinic',
    ]);
  });

  it('carries the whole workflow of one module, for one project', async () => {
    open('/frontend-testing');
    await screen.findByRole('heading', { name: 'Login & Crawl' });
    fireEvent.change(screen.getByLabelText('Project'), { target: { value: '2' } });
    await waitFor(() =>
      expect((screen.getByLabelText('Website URL') as HTMLInputElement).value).toBe(
        'https://site2.example.com',
      ),
    );

    for (const [tab, heading] of [
      ['2. Test Cases', 'Test Cases'],
      ['3. Execution', 'Test Execution'],
      ['4. Reports', 'Execution Reports'],
      ['Bug Reports', 'Bug Reports'],
    ]) {
      requests = [];
      fireEvent.click(screen.getByRole('link', { name: tab }));
      expect(await screen.findByRole('heading', { name: heading })).toBeTruthy();
      expect(screen.getByRole('heading', { name: 'Frontend Testing' })).toBeTruthy();
      expect(chosenProject()).toBe('2');
      // Nothing of the other module or the other project is fetched.
      const projectCalls = requests.filter((u) => /\/projects\/\d+\//.test(u));
      expect(projectCalls.every((u) => u.includes('/projects/2/'))).toBe(true);
      expect(requests.some((u) => /backend/.test(u))).toBe(false);
    }

    // The other module opens at the same step, with the same project.
    fireEvent.click(screen.getByRole('link', { name: '1. Login & Crawl' }));
    fireEvent.click(screen.getByRole('link', { name: 'API' }));
    await screen.findByRole('heading', { name: 'Login & APIs' });
    expect(chosenProject()).toBe('2');
  });

  it('filters the project list by environment', async () => {
    open('/backend-testing/test-cases');
    await screen.findByRole('heading', { name: 'Test Cases' });
    expect(chosenProject()).toBe('1');
    fireEvent.change(screen.getByLabelText('Environment Filter'), { target: { value: 'production' } });
    await waitFor(() => expect(chosenProject()).toBe('2'));
    expect(screen.queryByRole('option', { name: 'Shop (staging)' })).toBeNull();
    expect(address()).toBe('/backend-testing/test-cases?project=2');
  });

  it.each([
    ['/test-cases', '/frontend-testing/test-cases'],
    ['/approvals', '/frontend-testing/test-cases'],
    ['/backend-testing/approvals/7', '/backend-testing/test-cases?project=1'],
    ['/executions', '/frontend-testing/execution'],
    ['/execution-reports', '/frontend-testing/reports'],
    ['/reports', '/frontend-testing/bugs'],
    ['/backend-testing/unknown', '/backend-testing?project=1'],
  ])('sends %s to %s', async (from, to) => {
    open(from);
    await waitFor(() => expect(address()).toBe(to));
  });
});
