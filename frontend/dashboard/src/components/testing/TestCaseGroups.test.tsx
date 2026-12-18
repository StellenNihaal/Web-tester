import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../../api/client';
import App from '../../App';

const T = '2026-12-08T10:00:00Z';

function json(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => body,
  } as Response;
}

const batch = (id: number, number: number, pageCount: number) => ({
  id,
  number,
  start_url: 'https://site1.example.com',
  page_count: pageCount,
  test_case_count: 2,
  page_categories: {},
  created_at: T,
});

const testBatch = (id: number, number: number, crawlId: number, count: number) => ({
  id,
  number,
  crawl_batch_id: crawlId,
  test_case_count: count,
  created_at: T,
});

const testCase = (
  id: number,
  batchId: number | null,
  category: string,
  title: string,
  jobId: number | null = null,
) => ({
  id,
  generation_job_id: jobId,
  project_id: 1,
  crawl_batch_id: batchId,
  module_type: 'frontend',
  title,
  description: 'd',
  category,
  severity: 'medium',
  target_identifier: '/',
  is_destructive: false,
  structured_definition: { test_case_id: `FE-${id}`, priority: 'P1', steps: [] },
  expected_result: 'ok',
  approval_status: 'approved',
  version: 1,
  created_by_ai: true,
  created_at: T,
  updated_at: T,
});

const page = (id: number, path: string, category: string) => ({
  id,
  project_id: 1,
  url: `https://site1.example.com${path}`,
  route_path: path,
  title: path,
  category,
  requires_auth: false,
  http_status: 200,
  interactive_elements: {},
  navigation_links: [],
  discovered_at: T,
});

describe('Test cases per crawl batch and category', () => {
  let posted: { url: string; body: Record<string, unknown> }[];
  let testBatches: ReturnType<typeof testBatch>[];
  let cases: ReturnType<typeof testCase>[];

  let environment: string;

  beforeEach(() => {
    posted = [];
    environment = 'staging';
    testBatches = [];
    cases = [
      testCase(1, 11, 'form_validation', 'Old form test'),
      testCase(2, 12, 'form_validation', 'New form test'),
      testCase(3, 12, 'ui_interaction', 'New menu test'),
      testCase(4, null, 'form_validation', 'Hand-made test'),
    ];
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (init?.method === 'POST') {
        posted.push({ url, body: JSON.parse(String(init.body ?? '{}')) });
        return json({ id: 1, project_id: 1, job_type: 'frontend_generation', status: 'queued' });
      }
      if (url.endsWith('/api/health')) return json({ status: 'ok', database: 'connected' });
      if (url.endsWith('/v1/projects')) {
        return json([
          {
            id: 1,
            owner_id: 1,
            name: 'Shop',
            base_url: 'https://site1.example.com',
            api_base_url: null,
            swagger_url: null,
            allowed_domains: ['site1.example.com'],
            environment_type: environment,
            target_verified: true,
            created_at: T,
            updated_at: T,
          },
        ]);
      }
      if (url.endsWith('/crawl-batches')) return json([batch(12, 2, 2), batch(11, 1, 1)]);
      if (url.includes('/frontend/pages')) {
        return json(
          url.endsWith('crawl_batch_id=11')
            ? [page(1, '/old-price', 'pricing')]
            : [page(2, '/login', 'authentication'), page(3, '/features', 'product')],
        );
      }
      if (url.includes('/test-batches')) return json(testBatches);
      if (url.includes('/test-cases')) return json(cases);
      return json([]);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  const open = (path: string) =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>,
    );
  const ticked = () =>
    screen.getAllByRole('checkbox').filter((box) => (box as HTMLInputElement).checked).length;

  it('test cases: keeps each batch and category apart', async () => {
    open('/frontend-testing/test-cases');
    const newer = await screen.findByRole('region', { name: /^Crawl batch 2/ });
    const unlinked = screen.getByRole('region', { name: 'Not linked to a crawl' });

    const newForms = within(newer).getByRole('group', { name: 'Form validation' });
    expect(within(newForms).getByText(/New form test/)).toBeTruthy();
    expect(within(newForms).queryByText(/New menu test|Old form test/)).toBeNull();
    expect(within(newer).getByRole('group', { name: 'UI interaction' })).toBeTruthy();
    expect(screen.queryByText(/Old form test/)).toBeNull();
    expect(within(unlinked).getByText(/Hand-made test/)).toBeTruthy();

    // The category checkbox: its own header and its one test, not the same category elsewhere.
    fireEvent.click(within(newForms).getByLabelText('Select all Form validation tests'));
    expect(ticked()).toBe(2);
    expect(screen.getByText('Execute (1)')).toBeTruthy();

    // Choosing another batch hides the ticked test, so it does not run.
    fireEvent.change(screen.getByLabelText('Crawl batch'), { target: { value: '11' } });
    expect(await screen.findByText(/Old form test/)).toBeTruthy();
    expect(screen.queryByRole('region', { name: /^Crawl batch 2/ })).toBeNull();
    expect(screen.getByText('Execute (0)')).toBeTruthy();
  });

  it('test cases: offers, lists and generates for one batch only', async () => {
    open('/frontend-testing/test-cases');
    expect(await screen.findByText('Login & sign-up (1)')).toBeTruthy();
    expect(screen.getByText('Products & features (1)')).toBeTruthy();
    expect(screen.getByText(/New form test/)).toBeTruthy();
    expect(screen.queryByText(/Old form test/)).toBeNull();

    fireEvent.change(screen.getByLabelText('Crawl batch'), { target: { value: '11' } });
    expect(await screen.findByText('Pricing (1)')).toBeTruthy();
    expect(screen.queryByText('Login & sign-up (1)')).toBeNull();
    expect(screen.getByText(/Old form test/)).toBeTruthy();

    // With tests on the page, the form for new ones is folded away.
    fireEvent.click(screen.getByRole('button', { name: /^Generate new tests/ }));
    fireEvent.click(screen.getByRole('button', { name: /Generate .* Tests/ }));
    await waitFor(() => expect(posted.length).toBe(1));
    expect(posted[0].url).toContain('/jobs/generate-frontend');
    expect(posted[0].body.crawl_batch_id).toBe(11);
  });

  describe('with several test batches', () => {
    beforeEach(() => {
      testBatches = [testBatch(93, 3, 12, 1), testBatch(92, 2, 12, 1), testBatch(91, 1, 11, 1)];
      cases = [
        testCase(1, 11, 'form_validation', 'Batch one test', 91),
        testCase(2, 12, 'form_validation', 'Batch two test', 92),
        testCase(3, 12, 'form_validation', 'Batch three test', 93),
      ];
    });
    const choices = () =>
      [...(screen.getByLabelText('Test batch') as HTMLSelectElement).options].map((o) => o.value);

    it('test cases: shows the newest one, another one, or all of the chosen crawl', async () => {
      open('/frontend-testing/test-cases');
      expect(await screen.findByText('Batch three test')).toBeTruthy();
      expect(screen.queryByText('Batch two test')).toBeNull();
      expect(choices()).toEqual(['', '93', '92']);

      fireEvent.change(screen.getByLabelText('Test batch'), { target: { value: '92' } });
      expect(screen.getByText('Batch two test')).toBeTruthy();
      expect(screen.queryByText('Batch three test')).toBeNull();

      fireEvent.change(screen.getByLabelText('Test batch'), { target: { value: '' } });
      const second = screen.getByRole('group', { name: /^Test batch 2/ });
      expect(within(second).getByText('Batch two test')).toBeTruthy();
      expect(within(second).queryByText('Batch three test')).toBeNull();

      fireEvent.change(screen.getByLabelText('Crawl batch'), { target: { value: '11' } });
      expect(await screen.findByText('Batch one test')).toBeTruthy();
      expect(choices()).toEqual(['', '91']);
    });

    it('test cases: Select All takes only the chosen one', async () => {
      open('/frontend-testing/test-cases');
      fireEvent.change(await screen.findByLabelText('Test batch'), { target: { value: '92' } });
      expect(screen.getAllByText(/Batch two test/).length).toBeGreaterThan(0);
      expect(screen.queryByRole('group', { name: /^Test batch 3/ })).toBeNull();
      fireEvent.click(screen.getByRole('button', { name: /Select All/ }));
      expect(screen.getByText('Execute (1)')).toBeTruthy();

      // Another choice drops the selection, so no hidden test is approved or run.
      fireEvent.change(screen.getByLabelText('Test batch'), { target: { value: '93' } });
      expect(ticked()).toBe(0);
    });
  });

  describe('Execute', () => {
    const changes = (id: number, title: string, over: object) => ({
      ...testCase(id, 12, 'form_validation', title),
      ...over,
    });
    const run = () => posted.find((p) => p.url.includes('/jobs/run-'));
    const approved = () => posted.find((p) => p.url.includes('/batch-approve'));

    it('approves the ticked tests and adds their run to a job', async () => {
      cases = [
        changes(5, 'New test', { approval_status: 'pending' }),
        changes(6, 'Ready test', {}),
        changes(7, 'Rejected test', { approval_status: 'rejected' }),
        changes(8, 'Other test', { approval_status: 'pending' }),
      ];
      open('/frontend-testing/test-cases');
      const button = (await screen.findByText('Execute (0)')).closest('button') as HTMLButtonElement;
      expect(button.disabled).toBe(true);
      expect((screen.getByLabelText('Select Rejected test') as HTMLInputElement).disabled).toBe(true);

      fireEvent.click(screen.getByRole('button', { name: 'Select All' }));
      expect(screen.getByText('Execute (3)')).toBeTruthy(); // not the rejected one
      fireEvent.click(screen.getByLabelText('Select Other test'));
      fireEvent.change(screen.getByLabelText('Screen size'), { target: { value: '375x812' } });
      fireEvent.click(screen.getByText('Execute (2)'));

      await waitFor(() => expect(run()).toBeTruthy());
      expect(approved()?.body).toEqual({ test_case_ids: [5], confirm_destructive: false });
      expect(run()?.url).toContain('/projects/1/jobs/run-frontend');
      expect(run()?.body).toMatchObject({
        test_case_ids: [5, 6],
        confirm_destructive: false,
        viewport_width: 375,
        viewport_height: 812,
      });
      expect(posted.indexOf(approved()!)).toBeLessThan(posted.indexOf(run()!));
    });

    it('does not run a ticked test that the search hides', async () => {
      cases = [changes(5, 'Colour test', {}), changes(6, 'Language test', {})];
      open('/frontend-testing/test-cases');
      fireEvent.click(await screen.findByRole('button', { name: 'Select All' }));
      fireEvent.change(screen.getByLabelText('Search test cases'), { target: { value: 'lang' } });
      fireEvent.click(screen.getByText('Execute (1)'));
      await waitFor(() => expect(run()?.body.test_case_ids).toEqual([6]));
      expect(approved()).toBeUndefined();
    });

    it('asks first when a test changes data', async () => {
      cases = [changes(5, 'Creates staff', { approval_status: 'pending', is_destructive: true })];
      open('/frontend-testing/test-cases');
      const start = await screen.findByRole('button', { name: 'Execute FE-5' });
      expect(within(start.closest('tr')!).getByText('Yes')).toBeTruthy();
      fireEvent.click(start);
      const question = screen.getByRole('dialog', { name: 'Some tests are destructive' });
      expect(within(question).getByText(/Creates staff/)).toBeTruthy();
      fireEvent.click(within(question).getByRole('button', { name: 'Cancel' }));
      expect(posted).toEqual([]);

      fireEvent.click(screen.getByRole('button', { name: 'Execute FE-5' }));
      fireEvent.click(screen.getByRole('button', { name: 'Yes, execute 1 test(s)' }));
      await waitFor(() => expect(run()?.body.confirm_destructive).toBe(true));
      expect(approved()?.body.confirm_destructive).toBe(true);
    });

    it('never starts a test that changes data on production', async () => {
      environment = 'production';
      cases = [changes(5, 'Creates staff', { approval_status: 'pending', is_destructive: true })];
      open('/frontend-testing/test-cases');
      fireEvent.click(await screen.findByRole('button', { name: 'Execute FE-5' }));
      expect((await screen.findByRole('alert')).textContent).toContain('FE-5');
      expect(posted).toEqual([]);
    });
  });

  it('test cases: names the ticked pages only when some are left out', async () => {
    open('/frontend-testing/test-cases');
    const login = await screen.findByLabelText('Login & sign-up (1)');
    fireEvent.click(screen.getByRole('button', { name: /^Generate new tests/ }));
    const generate = screen.getByRole('button', { name: /Generate .* Tests/ });
    fireEvent.click(login);
    fireEvent.click(generate);
    await waitFor(() => expect(posted.length).toBe(1));
    expect(posted[0].body.focus).toBe('Focus on routes: /login');

    await waitFor(() => expect((generate as HTMLButtonElement).disabled).toBe(false));
    if (!(login as HTMLInputElement).checked) fireEvent.click(login);
    fireEvent.click(screen.getByLabelText('Products & features (1)'));
    fireEvent.click(generate);
    await waitFor(() => expect(posted.length).toBe(2));
    expect(posted[1].body.focus).toBeUndefined();
  });

  it('crawl: shows the pages of the chosen batch under their category', async () => {
    open('/frontend-testing');
    const login = await screen.findByRole('group', { name: 'Login & sign-up' });
    expect(within(login).getAllByText(/\/login/).length).toBeGreaterThan(0);
    expect(within(login).queryByText(/\/features/)).toBeNull();

    fireEvent.change(screen.getByLabelText('Crawl batch'), { target: { value: '11' } });
    expect(await screen.findByRole('group', { name: 'Pricing' })).toBeTruthy();
    expect(screen.queryByRole('group', { name: 'Login & sign-up' })).toBeNull();
  });
});
