import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import type { ProjectOverview } from '../api/projectHomeApi';
import App from '../App';
import { nextSteps } from '../components/testing/ProjectInsights';

const AT = '2026-12-31T10:00:00Z';
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

const project = {
  id: 1, owner_id: 1, name: 'Shop', base_url: 'https://staging.shop.com', api_base_url: null, swagger_url: null,
  allowed_domains: [], environment_type: 'staging', target_verified: false, created_at: AT, updated_at: AT,
};
const nothing: ProjectOverview = {
  project_id: 1, may_share: true, pages: 0, endpoints: 0, tests: 0, approved_tests: 0, runs: 0, schedules: 0, last_results: null, latest: { passed: 0, failed: 0, blocked: 0 },
  login: null, crawl_job_id: null, code_source: null, documents: [], test_files: [], outputs: [],
};
/** Tests were written and have run, so every tab opens. */
const used: ProjectOverview = {
  ...nothing, tests: 3, approved_tests: 3, runs: 1, latest: { passed: 1, failed: 1, blocked: 1 },
  last_results: { run_ids: [90], passed: 2, failed: 1, blocked: 0, finished_at: AT },
};
const testCase = (id: number, title: string, category: string, more = {}) => ({
  id, project_id: 1, module_type: 'frontend', title, description: '', category, severity: 'high', target_identifier: '/', is_destructive: false,
  structured_definition: { steps: [] }, expected_result: '', approval_status: 'approved', version: 1, created_by_ai: true, created_at: AT, updated_at: AT, ...more,
});
const run = (id: number, module: string, more = {}) => ({
  id, project_id: 1, module_type: module, status: 'completed', total_tests: 3, passed_tests: 2, failed_tests: 1, error_tests: 0, started_at: AT, finished_at: AT, created_at: AT, ...more,
});
const result = (id: number, runId: number, test: number, status: string) => ({
  id, test_run_id: runId, test_case_id: test, test_title: `Test ${test}`, status, artifacts: [], executed_at: AT,
});
const session = (id: number, more = {}) => ({
  id, project_id: 1, project_name: 'Shop', title: `Session ${id}`, status: 'idle', created_at: AT, updated_at: AT, messages: [], waiting_for: null,
  draft: null, thinking: false, jobs: [], crawl_job_id: null, proposed_ids: [], run_ids: [], failed_count: 0, documents: [], ...more,
});

let address = '';
function Address() {
  const { pathname, search } = useLocation();
  address = pathname + search;
  return null;
}

describe('The page of a project', () => {
  let overview: ProjectOverview;
  let tests: unknown[];
  let latest: unknown[];
  let sessions: unknown[];
  let sent: { method: string; url: string; body: unknown }[];
  let refuse: string | null;
  let noRuns: boolean;
  let going: boolean;
  let keys: unknown[];
  const address1 = { api_base_url: null, swagger_url: null, allowed_domains: ['shop.com'] };
  const environments = [
    { id: null, name: 'default', is_default: true, base_url: 'https://staging.shop.com', environment_type: 'staging', login: 'live', ...address1 },
    { id: 7, name: 'Live', is_default: false, base_url: 'https://shop.com', environment_type: 'production', login: null, ...address1 },
  ];
  const ciKey = { id: 4, name: 'GitHub Action', hint: 'once', created_at: AT, last_used_at: null };
  let environment: string;
  let liveState: 'open' | 'saved';
  const live = () => ({
    id: 'x', state: liveState, message: liveState === 'saved' ? 'Logged in to https://staging.shop.com/account' : '', url: 'https://staging.shop.com/login',
    signed_in: false, version: 1, width: 1280, height: 800, picture: 'AAAA',
  });

  beforeEach(() => {
    overview = used;
    latest = [{ test_case_id: 11, run_id: 90, status: 'failed', executed_at: AT, result_id: 1, cause: 'The page did not show what was expected', at_login: false, change: 'broke' }];
    tests = [];
    sessions = [];
    sent = [];
    refuse = null;
    noRuns = false;
    going = false;
    keys = [];
    environment = 'staging';
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (method !== 'GET') {
        sent.push({ method, url, body: typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body });
        if (method === 'DELETE') return new Response(null, { status: 204 });
        if (url.endsWith('/members')) return json({ user_id: 2, email: 'friend@example.com', name: null, is_owner: false }, 201);
        if (refuse && url.includes(refuse)) return json({ detail: 'Something is still running.' }, 409);
        if (url.endsWith('/live-login')) {
          liveState = 'open';
          return json(live(), 201);
        }
        if (url.endsWith('/save')) {
          liveState = 'saved';
          overview = { ...overview, login: { profile_id: 8, name: 'New', state: 'ok', message: null, checked_at: AT } };
        }
        if (/live-login\/x\//.test(url)) return new Response(null, { status: 204 });
        if (url.includes('/auth-profiles/')) return json({ success: false, message: 'A code is asked.' });
        if (method === 'PATCH') return json({ ...project, ...(JSON.parse(String(init?.body)) as object) });
        if (url.endsWith('/environments')) return json(environments, 201);
        if (url.endsWith('/default')) return json({ ...project, environment_name: 'Live' });
        if (url.endsWith('/ci-keys')) {
          keys = [ciKey];
          return json({ ...ciKey, key: 'wt_secret-once' }, 201);
        }
        return json(session(9), 201);
      }
      if (url.endsWith('/ai/models')) {
        const model = (id: string, provider: string, label: string, available = true) => ({ id, provider, label, available, hint: '' });
        return json({
          automatic: ['Google', 'OpenRouter'],
          models: [model('gemini:g4', 'Google', 'Gemini 4'), model('openai:sol', 'OpenAI', 'GPT-6.2 Sol'), model('openai:luna', 'OpenAI', 'GPT-6 Luna', false)],
        });
      }
      if (url.includes('/live-login/x?')) {
        await new Promise((done) => window.setTimeout(done, 20));
        return json(live());
      }
      if (url.endsWith('/auth/me')) return json({ id: 1, email: 'tester@example.com', full_name: 'Robin Example' });
      if (url.endsWith('/projects/1/overview')) return json(overview);
      if (url.endsWith('/projects/1/latest-results')) return json(latest);
      if (url.endsWith('/projects/1/members')) return json([{ user_id: 1, email: 'tester@example.com', name: null, is_owner: true }]);
      if (url.endsWith('/ci-keys')) return json(keys);
      if (url.endsWith('/environments')) return json(environments);
      if (url.endsWith('/exploration-notes')) return json(null);
      if (url.includes('/projects/1/activity')) return json([{ id: 5, text: 'ran 3 tests', who: 'Robin Example', action: 'x', created_at: AT }]);
      if (/\/v1\/test-cases\/\d+$/.test(url)) return json(tests.find((t) => url.endsWith(`/${(t as { id: number }).id}`)));
      if (url.includes('/projects/1/test-cases')) return json(tests);
      if (noRuns && /runs/.test(url)) return json([]);
      if (/frontend.*runs|runs.*frontend/.test(url)) return json([run(90, 'frontend', going ? { status: 'running' } : {})]);
      if (/backend.*runs|runs.*backend/.test(url)) return json([run(95, 'backend', { passed_tests: 3, failed_tests: 0 })]);
      if (url.endsWith('/runs/90')) return json(run(90, 'frontend'));
      if (url.endsWith('/runs/90/results')) return json([result(1, 90, 11, 'failed'), result(2, 90, 12, 'passed'), result(3, 90, 13, 'passed')]);
      if (url.endsWith('/chat/sessions/9')) return json(session(9));
      if (url.includes('/chat/sessions?')) return json(sessions);
      if (url.endsWith('/v1/projects')) return json([{ ...project, environment_type: environment }]);
      if (url.endsWith('/v1/projects/1')) return json({ ...project, environment_type: environment });
      return json([]);
    });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  const open = (path = '/?project=1') =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <App />
        <Address />
      </MemoryRouter>,
    );
  const details = () => screen.getByRole('region', { name: 'Details' });
  const openTab = async (name: string) => {
    fireEvent.click(await screen.findByRole('button', { name: 'Open another tab' }));
    fireEvent.click(within(screen.getByRole('list', { name: 'More tabs' })).getByRole('button', { name: new RegExp(`^${name}`) }));
    expect(screen.getByRole('tab', { name }).getAttribute('aria-selected')).toBe('true');
  };

  it('shows the menu of a new project, its sessions and who is signed in', async () => {
    overview = nothing;
    sessions = [session(3, { title: 'Shop', status: 'waiting' }), session(4, { title: 'Plan tests' })];
    open();
    const sidebar = screen.getByRole('navigation', { name: 'Sidebar Navigation' });
    await waitFor(() => expect(within(sidebar).getAllByText('Not Started')).toHaveLength(3));
    expect(within(sidebar).getAllByRole('link').map((l) => l.getAttribute('aria-label') ?? l.querySelector('span')?.textContent)).toEqual(
      expect.arrayContaining(['Back to all projects', 'Sources']),
    );
    // Nothing to see there yet, so they cannot be opened, in the + menu neither.
    for (const name of ['Test Cases', 'Test Runs', 'Insights']) {
      expect(within(sidebar).getByRole<HTMLButtonElement>('button', { name: new RegExp(`^${name}, not started`) }).disabled).toBe(true);
    }
    fireEvent.click(screen.getByRole('button', { name: 'Open another tab' }));
    expect(within(screen.getByRole('list', { name: 'More tabs' })).getAllByRole<HTMLButtonElement>('button').map((b) => b.disabled)).toEqual([false, true, true, false, true, false, false, false, false]);
    expect(screen.getByText('Opens as soon as the first tests are written.')).toBeTruthy();
    expect(within(sidebar).getByText('Waiting for you').className).toContain('text-blue-400');
    expect(await screen.findByText('Robin Example')).toBeTruthy();
    expect(screen.getByText('My workspace')).toBeTruthy();
    expect(screen.getByText('RE')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Onboarding Checklist/ }));
    expect(within(screen.getByRole('dialog')).getByText('Let me look at the website')).toBeTruthy();
  });

  it('counts what is there', async () => {
    overview = { ...nothing, tests: 22 };
    open();
    const sidebar = screen.getByRole('navigation', { name: 'Sidebar Navigation' });
    expect(await within(sidebar).findByText('22')).toBeTruthy();
    expect(within(sidebar).getAllByText('Not Started')).toHaveLength(2); // written, but nothing has run
    fireEvent.click(within(sidebar).getByRole('link', { name: 'Test Cases' }));
    expect(address).toBe('/?project=1&tab=tests');
    expect(await screen.findByRole('tab', { name: 'Test Cases' })).toBeTruthy();
  });

  it('offers more tabs, each with what it is for, and closes them again', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Open another tab' }));
    const menu = screen.getByRole('list', { name: 'More tabs' });
    expect(within(menu).getAllByRole('button').map((b) => b.textContent)).toEqual([
      'SourcesWhat the agent reads to understand your app. Better sources make better tests.',
      'Test CasesEvery test in this project, grouped by use case, with its latest result.',
      'Test RunsPast runs. Open one to view results or re-run.',
      'BugsEvery problem the tests have found, with its picture, its video and a suggested fix.',
      "InsightsHow this project's tests are doing, and what to do next.",
      'WebsiteChoose what is explored, see every page that was found, and write tests for some of them.',
      'APIImport your API or let the browser find it, and write tests for its endpoints.',
      'SEO CheckCan Google find, read and show your public pages?',
      'Code AnalysisLikely bugs and addresses found in your source code.',
    ]);
    fireEvent.click(within(menu).getByRole('button', { name: /^Sources/ }));
    expect(await within(details()).findByText('No code connected yet')).toBeTruthy();
    // The steps make room for the opened tab, but keep their names.
    expect(screen.getByRole('tab', { name: 'Setup' }).textContent).toBe('');
    fireEvent.click(screen.getByRole('button', { name: 'Close Sources' }));
    expect(screen.queryByRole('tab', { name: 'Sources' })).toBeNull();
    expect(screen.getByRole('tab', { name: 'Setup' }).getAttribute('aria-selected')).toBe('true');
    expect(screen.getByRole('tab', { name: 'Setup' }).textContent).toBe('Setup');
  });

  it('goes back and forward, and copies a link that opens the same view', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', Object.assign(Object.create(window.navigator), { clipboard: { writeText } }));
    overview = { ...used, runs: 2 };
    const { unmount } = open();
    await openTab('Sources');
    expect(await within(details()).findByText('No sources yet')).toBeTruthy();
    await openTab('Test Runs');
    fireEvent.click(await within(details()).findByRole('button', { name: /Website run #90/ }));
    expect(await screen.findByText('2 of 3 passed')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Copy link to this view' }));
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/?project=1&tab=runs&run=90`);

    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(await within(details()).findByText(/API run #95/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByRole('tab', { name: 'Sources' }).getAttribute('aria-selected')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Forward' }));
    fireEvent.click(screen.getByRole('button', { name: 'Forward' }));
    expect(await screen.findByText('2 of 3 passed')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Forward' }) as HTMLButtonElement).disabled).toBe(true);

    unmount();
    open('/?project=1&tab=runs&run=90');
    expect(await screen.findByText('2 of 3 passed')).toBeTruthy();
    vi.unstubAllGlobals();
  });

  it('shows what is empty and plans the tests from there', async () => {
    overview = nothing;
    open('/?project=1&tab=tests'); // an old link
    expect(await within(details()).findByText('No tests planned yet')).toBeTruthy();
    expect((within(details()).getByRole('button', { name: 'Run All 0' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(details()).getByRole('button', { name: 'Plan Tests' }));
    await waitFor(() => expect(address).toBe('/chat/9'));
    expect(sent[1].body).toEqual({ text: '/plan' });
  });

  it('explains the work before the first run', async () => {
    noRuns = true;
    overview = nothing;
    open('/?project=1&tab=insights');
    expect(await within(details()).findByText('Map your product, then test it')).toBeTruthy();
    expect(within(details()).getAllByRole('listitem').map((l) => l.querySelector('p')?.textContent)).toEqual([
      'Analyze sources', 'Map your use cases', 'Generate & Run', 'Review & re-run',
    ]);
    expect(within(details()).getByRole('button', { name: 'Plan Tests' })).toBeTruthy();
  });

  it('searches the sources and deletes a document after a question', async () => {
    const document = (id: number, name: string) => ({ id, kind: 'requirement' as const, name, chars: 10, cut: false, created_at: AT });
    overview = { ...nothing, code_source: 'you/app', documents: [document(1, 'Checkout.md'), document(2, 'Search.md')] };
    open();
    await openTab('Sources');
    expect(await within(details()).findByText('2 of 2 sources')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Search Sources'), { target: { value: 'check' } });
    expect(within(details()).queryByText('Search.md')).toBeNull();
    expect(within(details()).queryByText('you/app')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Delete Checkout.md' }));
    expect(sent).toHaveLength(0);
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(sent).toMatchObject([{ method: 'DELETE', url: expect.stringContaining('/documents/1') }]));
    fireEvent.click(screen.getByRole('button', { name: 'Add Source' }));
    fireEvent.click(within(screen.getByRole('list', { name: 'Kinds of sources' })).getByRole('button', { name: /^Code/ }));
    expect(screen.getByRole('dialog')).toBeTruthy();
  });

  it('lists every test by use case with its latest result, to search, filter and sort', async () => {
    tests = [testCase(11, '[FE-1] Coupon works', 'checkout'), testCase(12, 'Address is asked', 'checkout'), testCase(13, 'Search works', 'search', { approval_status: 'pending' })];
    open();
    await openTab('Test Cases');
    const names = () => within(details()).queryAllByRole('link').map((l) => l.textContent).filter(Boolean);
    const coupon = await within(details()).findByRole('row', { name: /CHECKOUT-011.*Failed.*Coupon works.*The page did not show what was expected/ });
    expect(within(coupon).getByRole('link').getAttribute('href')).toBe('/?project=1&tab=case&test=11');
    expect(within(details()).getByRole('row', { name: /SEARCH-013 Generated Search works/ })).toBeTruthy();
    expect(names()).toEqual(['Address is asked', 'Coupon works', 'Search works']);
    fireEvent.click(screen.getByRole('button', { name: 'Test Name' }));
    expect(names()).toEqual(['Coupon works', 'Address is asked', 'Search works']);

    fireEvent.change(screen.getByLabelText('Search Tests'), { target: { value: 'coup' } });
    expect(names()).toEqual(['Coupon works']);
    fireEvent.change(screen.getByLabelText('Search Tests'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }));
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'backend' } });
    expect(names()).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Clear Filters' }));
    const chips = screen.getByRole('group', { name: 'Latest status' });
    expect(within(chips).getAllByRole('button').map((b) => b.textContent)).toEqual(['All 3', 'Generated 2', 'Running 0', 'Passed 0', 'Failed 1', 'Blocked 0']);
    fireEvent.click(within(chips).getByRole('button', { name: 'Failed 1' }));
    expect(names()).toEqual(['Coupon works']);
    expect(within(details()).getByRole('button', { name: 'Run All 1' })).toBeTruthy();
    fireEvent.click(within(chips).getByRole('button', { name: 'All 3' }));
    fireEvent.click(screen.getByRole('button', { name: 'Close all use cases' }));
    expect(names()).toHaveLength(0);
  });

  it('runs tests at once, but asks before it changes data', async () => {
    tests = [testCase(11, 'Coupon works', 'checkout'), testCase(12, 'Place an order', 'checkout', { is_destructive: true, approval_status: 'pending' })];
    refuse = '/plan';
    open();
    await openTab('Test Cases');
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Coupon works' }));
    fireEvent.click(within(details()).getByRole('button', { name: 'Run 1' }));
    await waitFor(() => expect(sent).toHaveLength(3)); // refused, and the empty session is deleted
    expect(sent[1].body).toEqual({ test_case_ids: [11], run: true, confirm_destructive: false });

    refuse = null;
    fireEvent.click(screen.getByRole('checkbox', { name: 'Tick all tests shown' }));
    fireEvent.click(await within(details()).findByRole('button', { name: 'Run 2' }));
    const dialog = screen.getByRole('dialog', { name: 'These tests change data' });
    expect(dialog.textContent).toContain('1 of the 2 tests can create, change or delete data');
    expect(sent).toHaveLength(3);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Run' }));
    await waitFor(() => expect(address).toBe('/chat/9'));
    expect(sent[4].body).toEqual({ test_case_ids: [11, 12], run: true, confirm_destructive: true });
  });

  it('never lets tests that change data run on a live site', async () => {
    environment = 'production';
    tests = [testCase(11, 'Coupon works', 'checkout'), testCase(12, 'Place an order', 'checkout', { is_destructive: true })];
    open();
    await openTab('Test Cases');
    expect((await screen.findByRole<HTMLInputElement>('checkbox', { name: 'Place an order' })).disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Tick all tests shown' }));
    expect(within(details()).getByRole('button', { name: 'Run 1' })).toBeTruthy();
  });

  const failedLogin = { profile_id: 7, name: 'Tester', state: 'failed' as const, message: null, checked_at: AT };

  it('lets a person log in in the live browser, passing on clicks and keys', async () => {
    overview = { ...used, login: failedLogin };
    open();
    await openTab('Test Cases');
    const banner = await within(details()).findByRole('region', { name: 'Login' });
    expect(within(banner).getByText('Your login does not work')).toBeTruthy();
    fireEvent.click(within(banner).getByRole('button', { name: 'Update Test Account' }));
    const dialog = await screen.findByRole('dialog', { name: 'Log in to Shop' });
    const picture = await within(dialog).findByAltText('The website in the live browser');
    expect(sent[0]).toMatchObject({ url: expect.stringContaining('/projects/1/live-login'), body: { profile_id: 7 } });

    vi.spyOn(picture.parentElement as HTMLElement, 'getBoundingClientRect').mockReturnValue({ left: 10, top: 20, width: 640, height: 400 } as DOMRect);
    fireEvent.pointerDown(picture, { clientX: 110, clientY: 70, button: 0 });
    fireEvent.pointerUp(picture, { clientX: 110, clientY: 70, button: 0 });
    const field = within(dialog).getByLabelText(/Type into the live browser/);
    fireEvent.input(field, { target: { value: 'secret' } });
    fireEvent.keyDown(field, { key: 'Enter' });
    const events = () => sent.filter((s) => s.url.endsWith('/events')).flatMap((s) => (s.body as { events: unknown[] }).events);
    await waitFor(() =>
      expect(events().filter((e) => (e as { type: string }).type !== 'move')).toEqual([
        { type: 'down', x: 200, y: 100 }, { type: 'up', x: 200, y: 100 }, { type: 'text', text: 'secret' }, { type: 'key', key: 'Enter' },
      ]),
    );
    expect((field as HTMLTextAreaElement).value).toBe('');

    // Escape leaves the website, not the dialog; the button then ends the login.
    fireEvent.keyDown(field, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: 'Log in to Shop' })).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save This Login' }));
    expect(await within(dialog).findByText('Login captured')).toBeTruthy();
    expect(within(dialog).getByText('Logged in to https://staging.shop.com/account')).toBeTruthy();
    // The project now has a login that works: the banner goes, the window stays.
    await waitFor(() => expect(screen.queryByText('Your login does not work')).toBeNull());
    expect(within(dialog).getByText('Login captured')).toBeTruthy();
    expect(sent.filter((s) => s.url.endsWith('/live-login'))).toHaveLength(1);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Log In Again' }));
    await waitFor(() => expect(sent.filter((s) => s.url.endsWith('/live-login'))).toHaveLength(2));
  });

  it('asks for the login before it runs tests that need one', async () => {
    overview = { ...used, login: failedLogin };
    tests = [testCase(11, 'Coupon works', 'checkout', { structured_definition: { session: 'authenticated', steps: [] } }), testCase(12, 'Search works', 'search')];
    open();
    await openTab('Test Cases');
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Search works' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Coupon works' }));
    fireEvent.click(within(details()).getByRole('button', { name: 'Run 2' }));
    const dialog = await screen.findByRole('dialog', { name: 'Log in to Shop' });
    expect(sent.some((s) => s.url.endsWith('/plan'))).toBe(false);
    await within(dialog).findByAltText('The website in the live browser');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save This Login' }));
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Run 2 Tests' }));
    await waitFor(() => expect(sent.find((s) => s.url.endsWith('/plan'))?.body).toMatchObject({ run: true }));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('puts /plan into the message field for a test of your own', async () => {
    open();
    await openTab('Test Cases');
    fireEvent.click(screen.getByRole('button', { name: 'Test something else' }));
    expect(screen.getByLabelText<HTMLTextAreaElement>('Message').value).toBe('/plan ');
    expect(sent).toHaveLength(0);
  });

  it('opens a past run and runs its tests again without rejected ones, after a question about data', async () => {
    tests = [
      testCase(11, 'Coupon works', 'checkout'),
      testCase(12, 'Place an order', 'checkout', { is_destructive: true }),
      testCase(13, 'Search works', 'search', { approval_status: 'rejected' }),
    ];
    open();
    await openTab('Test Runs');
    expect(await within(details()).findByText(/API run #95/)).toBeTruthy();
    const newest = within(details()).getByRole('row', { name: /Website run #90/ });
    expect(within(newest).getByRole('img', { name: '1 failed' })).toBeTruthy();
    fireEvent.click(within(newest).getByRole('button', { name: 'Re-Run' }));
    fireEvent.click(screen.getByRole('button', { name: 'Re-Run All' }));
    const dialog = await screen.findByRole('dialog', { name: 'These tests change data' });
    expect(screen.getByText('1 test left out')).toBeTruthy(); // rejected
    expect(sent).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Run' }));
    await waitFor(() => expect(address).toBe('/chat/9'));
    expect(sent.map((s) => s.url.split('/chat/')[1])).toEqual(['sessions', 'sessions/9/plan']);
    expect(sent[1].body).toEqual({ test_case_ids: [11, 12], run: true, confirm_destructive: true });
  });

  it('runs only what did not pass again', async () => {
    tests = [testCase(11, 'Coupon works', 'checkout'), testCase(12, 'Search works', 'search')];
    open();
    await openTab('Test Runs');
    const newest = await within(details()).findByRole('row', { name: /Website run #90/ });
    fireEvent.click(within(newest).getByRole('button', { name: 'Re-Run' }));
    fireEvent.click(screen.getByRole('button', { name: 'Re-Run Failed' }));
    await waitFor(() => expect(sent[1]?.body).toEqual({ test_case_ids: [11], run: true, confirm_destructive: false }));
  });

  const atLogin = (id: number) => ({ test_case_id: id, run_id: 90, status: 'error', executed_at: AT, result_id: id, cause: 'The login did not work', at_login: true, change: null });

  it('says that tests are blocked at sign-in, and runs exactly these again', async () => {
    tests = [testCase(11, 'Coupon works', 'checkout'), testCase(12, 'Search works', 'search'), testCase(13, 'Menu opens', 'search')];
    latest = [atLogin(11), atLogin(12)];
    open();
    await openTab('Test Cases');
    const banner = await within(details()).findByRole('region', { name: 'Login' });
    expect(within(banner).getByText('2 tests are blocked at sign-in')).toBeTruthy();
    fireEvent.click(within(banner).getByRole('button', { name: 'Re-Run 2 Blocked' }));
    await waitFor(() => expect(sent[1]?.body).toMatchObject({ test_case_ids: [11, 12] }));
  });

  it('shows in Insights the issues by cause and how well each use case is tested', async () => {
    tests = [testCase(11, 'Coupon works', 'checkout'), testCase(12, 'Search works', 'search'), testCase(13, 'Menu opens', 'navigation')];
    latest = [atLogin(11), atLogin(12)];
    overview = { ...used, latest: { passed: 0, failed: 0, blocked: 2 } };
    open();
    await openTab('Insights');
    const next = await within(details()).findByRole('region', { name: 'Next Steps' });
    expect(next.textContent).toContain('WebTester has run 2 of your 3 tests. 0 passed and 2 need you.');
    expect(within(next).getByRole('button', { name: 'Add Test Account' })).toBeTruthy();
    expect(within(details()).getByText('0% passing · 2 to fix')).toBeTruthy();
    const issues = within(details()).getByRole('region', { name: 'Issues to Fix' });
    expect(within(issues).getByText('The login did not work')).toBeTruthy();
    expect(within(issues).getByText('CHECKOUT-011')).toBeTruthy();
    const coverage = within(details()).getByRole('region', { name: 'Use Case Coverage' });
    expect(within(coverage).getByText(/^1 test · 0 passed · 1 blocked · 0% pass rate/, { selector: 'tr:first-child p' })).toBeTruthy();
    fireEvent.click(within(coverage).getByRole('button', { name: 'Planned' }));
    expect(within(coverage).getAllByRole('row').slice(1).map((r) => r.querySelector('p')?.textContent)).toEqual(['Navigation']);
    fireEvent.click(within(issues).getByRole('button', { name: 'Run again: The login did not work' }));
    await waitFor(() => expect(sent[1]?.body).toMatchObject({ test_case_ids: [11, 12] }));
  });

  it('says what to do next, and does it in a new session', async () => {
    open();
    await openTab('Insights');
    expect(await within(details()).findByText('1 test did not pass in the newest run')).toBeTruthy();
    fireEvent.click(within(details()).getByRole('button', { name: 'Look at the Failures' }));
    await waitFor(() => expect(address).toBe('/chat/9'));
    expect(sent[1].body).toEqual({ text: '/failures' });
  });

  it('plans the first tests from the empty plan, and leaves no empty session when that fails', async () => {
    refuse = '/messages';
    open();
    fireEvent.click(await screen.findByRole('tab', { name: 'Plan' }));
    expect(screen.getByText('Not written yet')).toBeTruthy();
    fireEvent.click(await screen.findByRole('button', { name: 'Plan the Tests' }));
    expect(await screen.findByText('Something is still running.')).toBeTruthy();
    expect(sent.map((s) => s.method)).toEqual(['POST', 'POST', 'DELETE']);
    expect(address).toBe('/?project=1');
    refuse = null;
    fireEvent.click(screen.getByRole('button', { name: 'Plan the Tests' }));
    await waitFor(() => expect(address).toBe('/chat/9'));
    expect(sent.at(-1)?.body).toEqual({ text: '/plan' });
  });

  it('opens each setting next to the conversation, and the schedules', async () => {
    overview = { ...used, test_files: [{ name: 'photo.png', size_bytes: 2048 }] };
    open();
    const sidebar = screen.getByRole('navigation', { name: 'Sidebar Navigation' });
    fireEvent.click(await within(sidebar).findByRole('button', { name: 'Settings' }));
    expect(within(sidebar).getAllByRole('link').map((l) => l.textContent)).toEqual([
      'General', 'Environment', 'Run Behavior', 'Test Files', 'GitHub Action', 'Test Schedules', 'App Settings',
    ]);
    for (const name of ['General', 'Environment', 'Run Behavior', 'Test Files', 'GitHub Action']) {
      fireEvent.click(within(sidebar).getByRole('link', { name }));
      expect(await within(details()).findByRole('heading', { level: 2, name })).toBeTruthy();
      expect(screen.getByRole('tab', { name }).getAttribute('aria-selected')).toBe('true');
      expect(within(sidebar).getByRole('link', { name }).getAttribute('aria-current')).toBe('page');
    }
    fireEvent.click(screen.getByRole('tab', { name: 'Test Files' }));
    expect(within(details()).getByText('photo.png')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Close Test Files' }));
    expect(screen.queryByRole('tab', { name: 'Test Files' })).toBeNull();
  });

  it('switches the AI model below the message field, and the settings follow', async () => {
    open('/?project=1&tab=general');
    const setting = await within(details()).findByRole('button', { name: 'AI model: Automatic' });
    const small = screen.getAllByRole('button', { name: 'AI model: Automatic' }).find((b) => b !== setting)!;
    fireEvent.click(small);
    const menu = await screen.findByRole('menu', { name: 'AI model' });
    expect(within(menu).getByTitle('Asks Google, then OpenRouter')).toBeTruthy();
    expect(within(menu).getByRole('menuitemradio', { name: /Automatic/ }).getAttribute('aria-checked')).toBe('true');
    const luna = await within(menu).findByRole<HTMLButtonElement>('menuitemradio', { name: /GPT-6 Luna.*Needs key/ });
    expect(luna.disabled).toBe(true);
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'GPT-6.2 Sol' }));
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'AI model: GPT-6.2 Sol' })).toHaveLength(2));
    expect(sent.filter((s) => s.method === 'PATCH').map((s) => s.body)).toEqual([{ ai_model: 'openai:sol' }]);
    expect(screen.queryByRole('menu', { name: 'AI model' })).toBeNull();
  });

  it('saves the name and the extra instructions', async () => {
    open('/?project=1&tab=general');
    expect(await within(details()).findByText('Website')).toBeTruthy(); // in the bar
    fireEvent.change(within(details()).getByLabelText('Project Name'), { target: { value: ' Tea shop ' } });
    fireEvent.click(within(details()).getByRole('button', { name: 'Save Name' }));
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ method: 'PATCH', body: { name: 'Tea shop' } }));
    expect(within(details()).getByRole<HTMLButtonElement>('button', { name: 'Delete Project' }).disabled).toBe(false);

    const save = within(details()).getByRole<HTMLButtonElement>('button', { name: 'Save' });
    expect(save.disabled).toBe(true);
    fireEvent.change(within(details()).getByRole('textbox', { name: 'Extra Instructions' }), { target: { value: 'Test the cart first.' } });
    fireEvent.click(save);
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ method: 'PATCH', body: { extra_instructions: 'Test the cart first.' } }));
    expect(await within(details()).findByText('Website · with extra instructions')).toBeTruthy();
  });

  it('changes, adds and switches environments', async () => {
    open('/?project=1&tab=environment');
    const list = await within(details()).findByRole('list', { name: 'Environments' });
    expect(within(list).getByText('Google / SSO login')).toBeTruthy();
    fireEvent.click(within(list).getByRole('button', { name: /^default/ }));
    fireEvent.change(within(list).getByLabelText('Kind of site'), { target: { value: 'production' } });
    expect(within(list).getByText(/tests that change data never run here/)).toBeTruthy();
    fireEvent.click(within(list).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ method: 'PATCH', url: expect.stringMatching(/projects\/1$/), body: { environment_type: 'production', environment_name: 'default' } }));

    fireEvent.click(within(details()).getByRole('button', { name: 'Add Environment' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add Environment' });
    fireEvent.change(within(dialog).getByLabelText('Environment name'), { target: { value: 'QA' } });
    fireEvent.change(within(dialog).getByLabelText('Website address'), { target: { value: 'https://qa.shop.com' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add' }));
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ method: 'POST', url: expect.stringMatching(/environments$/), body: { name: 'QA', base_url: 'https://qa.shop.com', allowed_domains: [] } }));

    fireEvent.click(await within(details()).findByRole('button', { name: /^Live/ }));
    const before = sent.length;
    fireEvent.click(within(details()).getByRole('button', { name: 'Make Default' }));
    expect(sent).toHaveLength(before); // only after a question
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Make Default' }));
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ method: 'POST', url: expect.stringContaining('/environments/7/default') }));
  });

  it('saves how tests run together', async () => {
    open('/?project=1&tab=behavior');
    expect(await within(details()).findByText('Full HD — Default · signs in once per run')).toBeTruthy();
    fireEvent.click(within(details()).getByRole('switch', { name: 'Log in once per run' }));
    fireEvent.change(within(details()).getByLabelText('Device'), { target: { value: 'phone' } });
    fireEvent.click(within(details()).getByRole('switch', { name: /Run important new tests/ }));
    expect(sent).toHaveLength(0);
    fireEvent.click(within(details()).getByRole('button', { name: 'Save Changes' }));
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ method: 'PATCH', body: { login_once_per_run: false, device: 'phone', auto_run_new_tests: true } }));
    expect(await within(details()).findByText('Phone width · signs in for each test')).toBeTruthy();
  });

  it('explains test files while there are none, and takes a note about each', async () => {
    const { unmount } = open('/?project=1&tab=files');
    expect(await within(details()).findByText('One pool, every test')).toBeTruthy();
    unmount();
    overview = { ...used, test_files: [{ name: 'bill.pdf', size_bytes: 2048 }] };
    open('/?project=1&tab=files');
    fireEvent.click(await within(details()).findByRole('button', { name: /Add a note/ }));
    fireEvent.change(within(details()).getByLabelText('Note about bill.pdf'), { target: { value: 'A hotel bill' } });
    fireEvent.click(within(details()).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ method: 'PATCH', url: expect.stringContaining('test-files?name=bill.pdf'), body: { note: 'A hotel bill' } }));
  });

  it('makes a key for GitHub, shows it once and never puts it into the workflow', async () => {
    open('/?project=1&tab=github');
    expect(await within(details()).findByText('0 of 2')).toBeTruthy();
    fireEvent.click(within(details()).getByRole('button', { name: 'Make a Key' }));
    expect(await within(details()).findByText('wt_secret-once')).toBeTruthy();
    expect(await within(details()).findByText('1 of 2')).toBeTruthy();
    const file = () => within(details()).getByLabelText('Workflow file').textContent ?? '';
    expect(file()).toContain('${{ secrets.WEBTESTER_KEY }}');
    expect(file()).not.toContain('wt_secret');
    expect(file()).toContain('branches: [main]');
    fireEvent.change(within(details()).getByLabelText('Branch'), { target: { value: 'main]\n  x: [' } });
    expect(file()).not.toContain('x: [');
    expect(within(details()).getByRole<HTMLButtonElement>('button', { name: 'Copy File' }).disabled).toBe(true);
    fireEvent.click(within(details()).getByRole('checkbox', { name: 'A push to the branch' }));
    fireEvent.click(within(details()).getByRole('checkbox', { name: /Every pull request/ }));
    expect(file()).not.toMatch(/push:|pull_request:/);
    expect(within(details()).getByText('WebTester: 1 failed')).toBeTruthy(); // the newest results as a comment
    expect(within(details()).getByText(/only your own network can reach/)).toBeTruthy(); // the tests run on localhost
    fireEvent.click(await within(details()).findByRole('button', { name: /Delete the key ending in once/ }));
    expect(sent).toHaveLength(1);
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ method: 'DELETE', url: expect.stringContaining('/ci-keys/4') }));
  });

  it('lets the user set the width of the conversation, and remembers it', async () => {
    const { unmount } = open();
    const line = await screen.findByRole('separator', { name: 'Width of the conversation' });
    const chat = () => screen.getByRole('region', { name: 'New session' }).style.getPropertyValue('--chat-width');
    expect(chat()).toBe('min(42%, 36rem)');
    vi.spyOn(line.parentElement as HTMLElement, 'getBoundingClientRect').mockReturnValue({ left: 200, width: 1000 } as DOMRect);
    fireEvent.pointerMove(line, { clientX: 900 }); // without pressing, nothing happens
    expect(chat()).toBe('min(42%, 36rem)');
    fireEvent.pointerDown(line, { clientX: 620 });
    fireEvent.pointerMove(line, { clientX: 800 });
    fireEvent.pointerUp(line);
    fireEvent.pointerMove(line, { clientX: 300 });
    expect(chat()).toContain('60%');
    fireEvent.keyDown(line, { key: 'ArrowLeft' });
    expect(chat()).toContain('58%');
    unmount();
    open();
    expect((await screen.findByRole('separator', { name: 'Width of the conversation' })).getAttribute('aria-valuenow')).toBe('58');
    fireEvent.doubleClick(screen.getByRole('separator', { name: 'Width of the conversation' }));
    expect(chat()).toBe('min(42%, 36rem)');
    fireEvent.click(screen.getByRole('button', { name: 'Hide details' }));
    expect(screen.queryByRole('separator', { name: 'Width of the conversation' })).toBeNull();
  });

  it('keeps every testing tool one click away in the menu', async () => {
    open();
    const sidebar = screen.getByRole('navigation', { name: 'Sidebar Navigation' });
    fireEvent.click(await within(sidebar).findByRole('button', { name: 'Testing Tools' }));
    expect(within(sidebar).getAllByRole('link').map((l) => l.textContent)).toEqual(['Website', 'API', 'SEO Check', 'Code Analysis']);
    for (const name of ['Website', 'API', 'SEO Check', 'Code Analysis']) {
      fireEvent.click(within(sidebar).getByRole('link', { name }));
      expect(await within(details()).findByRole('heading', { level: 2, name })).toBeTruthy();
      expect(screen.getByRole('tab', { name }).getAttribute('aria-selected')).toBe('true');
    }
    fireEvent.click(within(sidebar).getByRole('button', { name: 'Back to the project' }));
    fireEvent.click(within(sidebar).getByRole('link', { name: 'Bugs' }));
    expect(await within(details()).findByText('No bug reports')).toBeTruthy();
  });

  it('opens the plan of a test, and lists those out of use apart', async () => {
    tests = [testCase(11, 'Coupon works', 'checkout'), testCase(12, 'Old test', 'checkout', { approval_status: 'rejected' })];
    open('/?project=1&tab=tests');
    fireEvent.click(await within(details()).findByRole('link', { name: 'Coupon works' }));
    expect(address).toBe('/?project=1&tab=case&test=11');
    expect(await within(details()).findByText('The test in plain words')).toBeTruthy();
    expect(screen.getByRole('tab', { name: 'Plan: Coupon works' })).toBeTruthy();
    fireEvent.click(within(details()).getByRole('button', { name: 'All Tests' }));
    expect(screen.getByText('1 test out of use')).toBeTruthy();
    expect(within(details()).getByRole('link', { name: 'Old test' }).getAttribute('href')).toBe('/?project=1&tab=case&test=12');
    // One ticked test can be changed from here too.
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Edit the ticked test' }).disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Coupon works' }));
    fireEvent.click(screen.getByRole('button', { name: 'Edit the ticked test' }));
    expect(await within(details()).findByText('The test in plain words')).toBeTruthy();
  });

  it('stops a run that is going on', async () => {
    going = true;
    open('/?project=1&tab=runs');
    fireEvent.click(await within(details()).findByRole('button', { name: 'Stop' }));
    await waitFor(() => expect(sent.map((s) => s.url)).toEqual([expect.stringContaining('/runs/90/cancel')]));
  });

  it('opens the activity log as a page, and shares the project', async () => {
    open();
    fireEvent.click(await screen.findByRole('link', { name: 'Activity Log' }));
    expect(await screen.findByText('ran 3 tests')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Share' }));
    const dialog = await screen.findByRole('dialog', { name: 'Share Shop' });
    fireEvent.change(await within(dialog).findByLabelText(/Email of a person/), { target: { value: 'friend@example.com' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Share' }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ method: 'POST', body: { email: 'friend@example.com' } });
  });
});

describe('nextSteps', () => {
  const titles = (o: Partial<ProjectOverview>) => nextSteps({ ...nothing, ...o }).map((s) => s.label);
  it('puts the most urgent first and names at most three', () => {
    expect(titles({})).toEqual(['Plan the Tests', 'Add Sources']);
    expect(titles({ tests: 5, approved_tests: 2 })).toEqual(['Run Them', 'Add Sources']);
    expect(titles({ tests: 5, approved_tests: 2, runs: 1, last_results: { run_ids: [1], passed: 0, failed: 0, blocked: 2, finished_at: null } })).toEqual([
      'Look at the Failures', 'Add Sources', 'Set a Schedule',
    ]);
  });
});
