import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import { AppLayout } from './AppLayout';

const project = { id: 7, name: 'Tea Shop', base_url: 'https://tea.example.com', updated_at: '2026-12-08T10:00:00Z' };

vi.mock('../../api/projects', () => ({ listProjects: () => Promise.resolve([project]) }));
vi.mock('../../api/chatApi', () => ({
  listSessions: () => Promise.resolve([{ id: 3, project_id: 7, title: 'First talk', status: 'idle', activity: null, updated_at: '2026-12-08T10:00:00Z' }]),
  onSessionsChanged: () => () => {},
}));
vi.mock('../chat/useProjectOverview', () => ({ useProjectOverview: () => ({ overview: null }) }));
vi.mock('../../auth/AuthContext', () => ({ useAuth: () => ({ userEmail: 'robin@example.com', fullName: 'Robin Example', logout: () => {} }) }));

beforeEach(() => window.localStorage.clear());

const open = () =>
  render(
    <MemoryRouter initialEntries={['/?project=7']}>
      <AppLayout>page</AppLayout>
    </MemoryRouter>,
  );

it('folds to icons that still work, and remembers it', async () => {
  const view = open();
  const nav = within(screen.getByRole('navigation', { name: 'Sidebar Navigation' }));
  expect(await nav.findByText('First talk')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Hide navigation' }));

  expect(nav.getByRole('link', { name: 'Sources' }).getAttribute('title')).toBe('Sources');
  expect(nav.getByRole('link', { name: 'New Session' })).toBeTruthy();
  expect(nav.queryByText('First talk')).toBeNull();
  fireEvent.click(nav.getByRole('button', { name: 'Testing Tools' }));
  fireEvent.click(nav.getByRole('button', { name: 'Back to the project' }));

  view.unmount();
  open();
  fireEvent.click(screen.getByRole('button', { name: 'Show navigation' }));
  expect(await screen.findByText('First talk')).toBeTruthy();
});
