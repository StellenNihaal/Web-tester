import type { ReactElement } from 'react';
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { Project } from '../../api/projects';
import { AuthProvider } from '../../auth/AuthContext';
import { BackgroundJobsProvider } from '../../context/BackgroundJobsContext';
import { ToastProvider } from '../ui';

/** For tests: a tab of the project page on its own, with what every page has around it. */
export function renderPanel(panel: ReactElement) {
  return render(
    <MemoryRouter>
      <ToastProvider>
        <AuthProvider>
          <BackgroundJobsProvider>{panel}</BackgroundJobsProvider>
        </AuthProvider>
      </ToastProvider>
    </MemoryRouter>,
  );
}

export const testProject = (more: Partial<Project> = {}): Project => ({
  id: 1,
  owner_id: 1,
  name: 'Shop',
  base_url: 'https://staging.example.com',
  api_base_url: null,
  swagger_url: null,
  allowed_domains: ['staging.example.com'],
  environment_type: 'staging',
  target_verified: true,
  created_at: '2026-12-08T10:00:00Z',
  updated_at: '2026-12-08T10:00:00Z',
  ...more,
});
