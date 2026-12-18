import { render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { TestResultRecord, TestRunRecord } from '../../api/executions';
import { ResultWindow } from './ResultWindow';

import type { BackgroundJob } from '../../api/jobsApi';

const jobs: { active: BackgroundJob[] } = { active: [] };
vi.mock('../../context/BackgroundJobsContext', () => ({
  useBackgroundJobs: () => ({ activeJobs: jobs.active, trackJob: vi.fn() }),
}));

const run = {
  id: 7,
  project_id: 1,
  module_type: 'frontend',
  auth_profile_id: null,
  browser: 'chromium',
  viewport_width: 1920,
  viewport_height: 1080,
  status: 'completed',
} as unknown as TestRunRecord;

const picture = (id: number, name: string) => ({
  id,
  test_result_id: 70,
  artifact_type: 'screenshot',
  file_path: `screenshots/${name}`,
  mime_type: 'image/png',
  size_bytes: 10,
  created_at: '2026-12-18T10:00:00Z',
});

function result(status: string): TestResultRecord {
  return {
    id: 70,
    test_run_id: 7,
    test_case_id: 5,
    status,
    duration_ms: 1000,
    explanation: 'The Save button was covered by a pop-up.',
    step_outcomes: ['passed', 'error', 'not_run'],
    artifacts: [picture(1, 'run_7_result_70_step_01_navigate.png'), picture(2, 'run_7_result_70_final.png')],
  } as unknown as TestResultRecord;
}

describe('ResultWindow', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    jobs.active = [];
  });

  function mockServer() {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/test-cases/5')) {
        return new Response(
          JSON.stringify({
            id: 5,
            module_type: 'frontend',
            expected_result: 'Saved',
            is_destructive: true,
            structured_definition: {
              steps: [
                { action: 'navigate', url: '/booking-settings' },
                { action: 'click', selector: '#save', target_description: 'Save button' },
                { action: 'assert_url', url: '/booking-settings' },
              ],
            },
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }
      return new Response(new Blob(['png'], { type: 'image/png' }), { status: 200 });
    });
  }

  it('shows the picture with the red box and the step where a failed test went wrong', async () => {
    mockServer();
    render(<ResultWindow run={run} result={result('error')} onClose={() => {}} />);
    const where = await screen.findByRole('region', { name: 'Where it went wrong' });
    expect(await within(where).findByAltText(/with the place marked in red/)).toBeTruthy();
    expect(await within(where).findByText(/Step 2: .*Save button/)).toBeTruthy();
  });

  it('shows nothing of that kind for a test that passed', async () => {
    mockServer();
    render(
      <ResultWindow
        run={run}
        result={{ ...result('passed'), explanation: null } as TestResultRecord}
        onClose={() => {}}
      />,
    );
    await screen.findByText('Saved');
    expect(screen.queryByRole('region', { name: 'Where it went wrong' })).toBeNull();
  });

  it('cannot start the test again while it is still running', async () => {
    mockServer();
    jobs.active = [
      { id: 9, project_id: 1, job_type: 'frontend_execution', status: 'running', test_case_ids: [5] } as BackgroundJob,
    ];
    render(<ResultWindow run={run} result={result('error')} onClose={() => {}} />);
    await screen.findByText('Saved');
    const button = screen.getByRole('button', { name: /Running/ });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole('button', { name: /Run again/ })).toBeNull();
  });
});
