import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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

describe('Addresses of the former testing modules', () => {
  beforeEach(() => {
    window.sessionStorage.clear(); // a page of the last test may have written while it was closing
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('/api/health')) return json({ status: 'ok', database: 'connected' });
      if (url.endsWith('/api/api/v1/projects')) {
        return json([project(1, 'Shop', 'staging'), project(2, 'Clinic', 'production')]);
      }
      if (/\/(runs\/90|test-cases\/11|reports\/70)$/.test(url)) return json({ project_id: 2 });
      if (url.endsWith('/runs/404')) throw new Error('Run not found');
      const one = /\/v1\/projects\/(\d)$/.exec(url);
      if (one) return json(project(Number(one[1]), 'Shop', 'staging'));
      return json([]);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('shows the pages of the open project in the sidebar, and those of all projects elsewhere', async () => {
    open('/activity');
    const sidebar = screen.getByRole('navigation', { name: 'Sidebar Navigation' });
    await within(sidebar).findByText('Shop');
    expect(within(sidebar).getAllByRole('link').map((l) => l.textContent)).toEqual([
      'Shop', 'Sources', 'Test Cases', 'Test Runs', 'Bugs', 'Insights', 'New Session',
    ]);
    // Settings has a menu of its own, for the same project.
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Settings' }));
    expect(within(sidebar).getAllByRole('link').map((l) => l.textContent)).toEqual([
      'General', 'Environment', 'Run Behavior', 'Test Files', 'GitHub Action', 'Test Schedules', 'App Settings',
    ]);
    fireEvent.click(within(sidebar).getByRole('link', { name: 'App Settings' }));
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeTruthy();
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Back to the project' }));
    fireEvent.click(within(sidebar).getByRole('link', { name: 'Back to all projects' }));
    expect(within(sidebar).getAllByRole('link').map((l) => l.textContent)).toEqual([
      'Home', 'All Projects', 'Test Schedules', 'Settings', 'New Project', 'Shop', 'Clinic',
    ]);
  });

  it.each([
    ['/frontend-testing?project=2', '/?project=2&tab=website'],
    ['/backend-testing?project=2', '/?project=2&tab=api'],
    ['/frontend-testing/test-cases?project=2', '/?project=2&tab=tests'],
    ['/frontend-testing/test-cases/11?project=2', '/?project=2&tab=case&test=11'],
    ['/backend-testing/execution/90?project=2', '/?project=2&tab=runs&run=90'],
    ['/frontend-testing/execution/batch/3?project=2', '/?project=2&tab=runs'],
    ['/frontend-testing/reports?project=2', '/?project=2&tab=runs'],
    ['/frontend-testing/reports/90?project=2', '/?project=2&tab=report&run=90'],
    ['/frontend-testing/bugs/70?project=2', '/?project=2&tab=bugs&bug=70'],
    ['/projects/2', '/?project=2&tab=general'],
    ['/seo-testing?project=2', '/?project=2&tab=seo'],
    ['/code-analysis?project=2', '/?project=2&tab=code'],
    ['/sources?project=2', '/?project=2&tab=sources'],
    // Without a project: the one the record belongs to, or the first one.
    ['/executions/90', '/?project=2&tab=runs&run=90'],
    ['/execution-reports/90', '/?project=2&tab=report&run=90'],
    ['/reports/70', '/?project=2&tab=bugs&bug=70'],
    ['/test-cases/11', '/?project=2&tab=case&test=11'],
    ['/approvals', '/?project=1&tab=tests'],
    ['/reports', '/?project=1&tab=bugs'],
  ])('leads %s to %s', async (from, to) => {
    open(from);
    await waitFor(() => expect(address()).toBe(to));
  });

  it('says so when a record is gone or the address never existed', async () => {
    open('/executions/404');
    expect(await screen.findByText('This is not there any more')).toBeTruthy();
    cleanup();
    open('/nowhere');
    expect(await screen.findByText('This page does not exist')).toBeTruthy();
  });
});
