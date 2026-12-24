import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

describe('AI Test Case Generation Interface', () => {
  beforeEach(() => {
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('generates frontend and backend test cases separately without auto-executing', async () => {
    const feCases: unknown[] = [];
    const beCases: unknown[] = [];
    let executedRunCalled = false;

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
              name: 'AI Gen App',
              base_url: 'https://app.example.com',
              api_base_url: 'https://api.example.com',
              swagger_url: null,
              allowed_domains: ['app.example.com'],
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
          json: async () => [{ id: 1, route_path: '/login', title: 'Login', url: 'https://app.example.com/login' }],
        } as Response;
      }
      if (url.includes('/backend/endpoints')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [{ id: 1, method: 'GET', path: '/users', summary: 'List users' }],
        } as Response;
      }
      if (url.includes('/jobs/generate-frontend') && method === 'POST') {
        const created = {
          id: 10,
          project_id: 1,
          module_type: 'frontend',
          title: '[FE-001] Valid login',
          generation_job_id: 81, // the job that wrote it: its test batch
          description: 'Tests login form',
          category: 'authentication',
          severity: 'critical',
          target_identifier: '/login',
          is_destructive: false,
          structured_definition: {
            test_case_id: 'FE-001',
            priority: 'P0',
            preconditions: ['User exists'],
            steps: [{ action: 'navigate', url: '/login' }],
          },
          expected_result: 'Redirects to /dashboard',
          approval_status: 'pending',
          version: 1,
          created_by_ai: true,
          created_at: '2026-12-08T10:00:00Z',
          updated_at: '2026-12-08T10:00:00Z',
        };
        feCases.push(created);
        return {
          ok: true,
          status: 202,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            id: 81,
            project_id: 1,
            user_id: 1,
            job_type: 'frontend_test_generation',
            status: 'completed',
            progress_percent: 100,
            current_step: 'Generated 1 frontend test case(s)',
            result_reference: { generated_count: 1, test_case_ids: [10] },
            created_at: '2026-12-08T10:00:00Z',
            updated_at: '2026-12-08T10:00:02Z',
          }),
        } as Response;
      }
      if (url.includes('/jobs/generate-backend') && method === 'POST') {
        const created = {
          id: 20,
          project_id: 1,
          module_type: 'backend',
          title: '[BE-001] List users 200',
          generation_job_id: 82,
          description: 'Tests GET /users',
          category: 'functional',
          severity: 'high',
          target_identifier: 'GET /users',
          is_destructive: false,
          structured_definition: {
            test_case_id: 'BE-001',
            priority: 'P1',
            preconditions: [],
            request: { method: 'GET', path: '/users' },
            assertions: { expected_status_codes: [200] },
          },
          expected_result: 'HTTP 200',
          approval_status: 'pending',
          version: 1,
          created_by_ai: true,
          created_at: '2026-12-08T10:00:00Z',
          updated_at: '2026-12-08T10:00:00Z',
        };
        beCases.push(created);
        return {
          ok: true,
          status: 202,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            id: 82,
            project_id: 1,
            user_id: 1,
            job_type: 'backend_test_generation',
            status: 'completed',
            progress_percent: 100,
            current_step: 'Generated 1 backend test case(s)',
            result_reference: { generated_count: 1, test_case_ids: [20] },
            created_at: '2026-12-08T10:00:00Z',
            updated_at: '2026-12-08T10:00:02Z',
          }),
        } as Response;
      }
      if (url.includes('/test-cases?module_type=frontend')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [...feCases],
        } as Response;
      }
      if (url.includes('/test-cases?module_type=backend')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => [...beCases],
        } as Response;
      }
      if (url.includes('/runs')) {
        executedRunCalled = true;
      }
      return {
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => [],
      } as Response;
    });

    render(
      <MemoryRouter initialEntries={['/test-cases']}>
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Test Cases' })).toBeTruthy();
      expect(screen.getByText('/login')).toBeTruthy();
    });
    // API endpoints belong to the other module.
    expect(screen.queryByText('GET /users')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Generate Backend Tests' })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Generate Frontend Tests' }));
    await waitFor(() => {
      expect(screen.getByText('FE-001')).toBeTruthy();
      expect(screen.getByText('Valid login')).toBeTruthy();
    });

    // Inspect details modal
    fireEvent.click(screen.getByRole('button', { name: 'Inspect' }));
    expect(screen.getByRole('dialog', { name: 'Valid login' })).toBeTruthy();
    expect(screen.getByText('User exists')).toBeTruthy();
    expect(screen.getByText('Open the page /login')).toBeTruthy();
    expect(screen.getByText('Redirects to /dashboard')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'Close' })[0]);

    fireEvent.click(screen.getByRole('link', { name: 'Backend Testing' }));
    fireEvent.click(await screen.findByRole('link', { name: '2. Test Cases' }));
    await waitFor(() => expect(screen.getByText('GET /users')).toBeTruthy());
    expect(screen.queryByText('Valid login')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Generate Backend Tests' }));
    await waitFor(() => {
      expect(screen.getByText('BE-001')).toBeTruthy();
      expect(screen.getByText('List users 200')).toBeTruthy();
    });

    expect(executedRunCalled).toBe(false);
  });

  it('edits, rejects and takes back one test', async () => {
    let tc = {
      id: 101,
      project_id: 1,
      module_type: 'frontend',
      title: 'Home loads',
      description: 'd',
      category: 'navigation',
      severity: 'medium',
      target_identifier: '/',
      is_destructive: false,
      structured_definition: { test_case_id: 'FE-001', priority: 'P1', steps: [] },
      expected_result: 'Home renders',
      approval_status: 'approved',
      version: 1,
      created_by_ai: true,
      created_at: '2026-12-08T10:00:00Z',
      updated_at: '2026-12-08T10:00:00Z',
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (init?.method === 'PATCH') {
        const { is_destructive } = JSON.parse(String(init.body));
        tc = { ...tc, is_destructive, version: 2, approval_status: 'invalidated' };
      }
      if (url.endsWith('/reject')) tc = { ...tc, approval_status: 'rejected' };
      if (url.endsWith('/approve')) tc = { ...tc, approval_status: 'approved' };
      const body = url.includes('/test-cases/101')
        ? tc
        : url.endsWith('/v1/projects')
          ? [
              {
                id: 1,
                name: 'App',
                base_url: 'https://a.example.com',
                environment_type: 'staging',
                allowed_domains: [],
              },
            ]
          : [];
      return {
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => body,
      } as Response;
    });
    render(
      <MemoryRouter initialEntries={['/frontend-testing/test-cases/101?project=1']}>
        <App />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByLabelText('Expected Result'), { target: { value: 'With header' } });
    fireEvent.change(screen.getByLabelText('Destructive'), { target: { value: 'yes' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));
    expect(await screen.findByText('v2')).toBeTruthy();
    expect(screen.getByText('Changed')).toBeTruthy();
    expect(screen.getByText('Destructive')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
    expect(await screen.findByText(/rejected and cannot be executed/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Use this test again' }));
    expect(await screen.findByText('Ready')).toBeTruthy();
  });

  it('marks a test as destructive from the Inspect window and keeps it ready', async () => {
    let tc = {
      id: 102,
      project_id: 1,
      module_type: 'frontend',
      title: '[FE-002] Filter staff',
      description: 'd',
      category: 'ui_interaction',
      severity: 'medium',
      target_identifier: '/staff',
      is_destructive: false,
      structured_definition: { test_case_id: 'FE-002', priority: 'P1', steps: [] },
      expected_result: 'Filtered',
      approval_status: 'approved',
      version: 1,
      created_by_ai: true,
      created_at: '2026-12-08T10:00:00Z',
      updated_at: '2026-12-08T10:00:00Z',
    };
    const sent: unknown[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body));
        sent.push(body);
        tc = {
          ...tc,
          is_destructive: body.is_destructive,
          structured_definition: { ...tc.structured_definition, destructive_reason: 'You marked it as destructive.' },
        } as typeof tc;
      }
      const body = url.includes('/test-cases/102')
        ? tc
        : url.includes('/projects/1/test-cases')
          ? [tc]
          : url.endsWith('/v1/projects')
            ? [
                {
                  id: 1,
                  name: 'App',
                  base_url: 'https://a.example.com',
                  environment_type: 'staging',
                  allowed_domains: [],
                },
              ]
            : [];
      return {
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => body,
      } as Response;
    });
    render(
      <MemoryRouter initialEntries={['/frontend-testing/test-cases?project=1']}>
        <App />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Inspect' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Mark as destructive' }));
    expect(await screen.findByText('You marked it as destructive.')).toBeTruthy();
    expect(sent).toEqual([{ is_destructive: true }]);
    expect(screen.getByRole('button', { name: 'Mark as not destructive' })).toBeTruthy();
  });

  it('switches on running new tests by themselves for the project', async () => {
    const project = {
      id: 1,
      name: 'App',
      base_url: 'https://a.example.com',
      environment_type: 'staging',
      allowed_domains: [],
      auto_run_new_tests: false,
    };
    const patches: unknown[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      let body: unknown = [];
      if (url.endsWith('/v1/projects/1') && init?.method === 'PATCH') {
        patches.push(JSON.parse(String(init.body)));
        body = { ...project, auto_run_new_tests: true };
      } else if (url.endsWith('/v1/projects')) {
        body = [project];
      }
      return {
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => body,
      } as Response;
    });
    render(
      <MemoryRouter initialEntries={['/frontend-testing/test-cases?project=1']}>
        <App />
      </MemoryRouter>,
    );
    const box = (await screen.findByLabelText(/Run new tests by themselves/)) as HTMLInputElement;
    expect(box.checked).toBe(false);
    fireEvent.click(box);
    await waitFor(() => expect(box.checked).toBe(true));
    expect(patches).toEqual([{ auto_run_new_tests: true }]);
    expect(await screen.findByText('New tests will run by themselves')).toBeTruthy();
  });

  it('shows tests that are already running and does not let them start again', async () => {
    const tc = (id: number, code: string) => ({
      id,
      project_id: 1,
      module_type: 'frontend',
      title: `[${code}] Test ${id}`,
      description: 'd',
      category: 'ui_interaction',
      severity: 'high',
      target_identifier: '/staff',
      is_destructive: false,
      structured_definition: { test_case_id: code, priority: 'P1', steps: [] },
      expected_result: 'ok',
      approval_status: 'approved',
      version: 1,
      created_by_ai: true,
      created_at: '2026-12-08T10:00:00Z',
      updated_at: '2026-12-08T10:00:00Z',
    });
    const runJob = {
      id: 9,
      project_id: 1,
      user_id: 1,
      job_type: 'frontend_execution',
      status: 'running',
      progress_percent: 10,
      current_step: 'Running',
      test_case_ids: [201],
      created_at: '2026-12-08T10:00:00Z',
      updated_at: '2026-12-08T10:00:00Z',
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      const body = url.endsWith('/v1/jobs/active')
        ? [runJob]
        : url.includes('/projects/1/test-cases')
          ? [tc(201, 'FE-201'), tc(202, 'FE-202')]
          : url.endsWith('/v1/projects')
            ? [
                {
                  id: 1,
                  name: 'App',
                  base_url: 'https://a.example.com',
                  environment_type: 'staging',
                  allowed_domains: [],
                },
              ]
            : [];
      return {
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => body,
      } as Response;
    });
    render(
      <MemoryRouter initialEntries={['/frontend-testing/test-cases?project=1']}>
        <App />
      </MemoryRouter>,
    );
    const busy = (await screen.findByRole('button', { name: 'Execute FE-201' })) as HTMLButtonElement;
    await waitFor(() => expect(busy.disabled).toBe(true));
    expect(within(busy.closest('tr') as HTMLElement).getByText('Running')).toBeTruthy();
    expect((screen.getByLabelText('Select [FE-201] Test 201') as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: 'Execute FE-202' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('opens the batch the AI is writing and shows its tests while more come', async () => {
    const writing = {
      id: 77,
      project_id: 1,
      user_id: 1,
      job_type: 'frontend_test_generation',
      status: 'running',
      progress_percent: 60,
      current_step: "Writing tests 16–30 of 30 (part 2 of 2): waiting for the AI's answer · 0:31",
      test_case_ids: [],
      created_at: '2026-12-23T10:00:00Z',
      updated_at: '2026-12-23T10:01:00Z',
    };
    const written = {
      id: 301,
      project_id: 1,
      module_type: 'frontend',
      title: '[FE-001] Save booking settings',
      description: 'd',
      category: 'ui_interaction',
      severity: 'critical',
      target_identifier: '/booking-settings',
      is_destructive: false,
      structured_definition: { test_case_id: 'FE-001', priority: 'P0', steps: [] },
      expected_result: 'ok',
      approval_status: 'pending',
      version: 1,
      created_by_ai: true,
      generation_job_id: 77,
      crawl_batch_id: null,
      created_at: '2026-12-23T10:01:00Z',
      updated_at: '2026-12-23T10:01:00Z',
    };
    const older = { ...written, id: 300, title: '[FE-001] Older test', generation_job_id: 50 };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      const body = url.endsWith('/v1/jobs/active')
        ? [writing]
        : url.includes('/test-batches')
          ? [{ id: 50, number: 3, crawl_batch_id: null, test_case_count: 1, created_at: '2026-12-20T10:00:00Z' }]
          : url.includes('/projects/1/test-cases')
            ? [older, written]
            : url.endsWith('/v1/projects')
              ? [
                  {
                    id: 1,
                    name: 'App',
                    base_url: 'https://a.example.com',
                    environment_type: 'staging',
                    allowed_domains: [],
                  },
                ]
              : [];
      return {
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => body,
      } as Response;
    });
    render(
      <MemoryRouter initialEntries={['/frontend-testing/test-cases?project=1']}>
        <App />
      </MemoryRouter>,
    );
    const picker = (await screen.findByRole('combobox', { name: 'Test batch' })) as HTMLSelectElement;
    await waitFor(() => expect(picker.value).toBe('77'));
    expect(picker.selectedOptions[0].textContent).toContain('Test batch 4');
    expect(picker.selectedOptions[0].textContent).toContain('being written');
    expect(await screen.findByText('Save booking settings')).toBeTruthy();
    expect(screen.queryByText('Older test')).toBeNull();
    expect(screen.getByText(/1 test\(s\) written so far\. More are coming: Writing tests 16–30 of 30/)).toBeTruthy();
  });
});
