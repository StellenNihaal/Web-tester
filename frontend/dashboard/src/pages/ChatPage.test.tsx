import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

const AT = '2026-12-31T10:00:00Z';

function json(body: unknown, status = 200) {
  return new Response(body === null ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const project = {
  id: 1, owner_id: 1, name: 'Shop', base_url: 'https://staging.shop.com', api_base_url: null, swagger_url: null,
  allowed_domains: [], environment_type: 'staging', target_verified: false, created_at: AT, updated_at: AT,
};
const draft = {
  name: 'Shop', base_url: 'https://shop.com', api_base_url: null, environment_type: null as string | null, sign_in: 'none', focus: null,
};
const testCase = (id: number, title: string, more = {}) => ({
  id, project_id: 1, module_type: 'frontend', title, description: `About ${title}`, category: 'search', severity: 'high',
  target_identifier: '/', is_destructive: false, structured_definition: { steps: [{ action: 'navigate', target: '/' }] },
  expected_result: '', approval_status: 'pending', version: 1, created_by_ai: true, created_at: AT, updated_at: AT, ...more,
});
const say = (id: number, text: string, card: unknown = null, role = 'assistant') => ({ id, role, text, card, created_at: AT });
const session = (more = {}) => ({
  id: 7, project_id: 1, project_name: 'Shop', title: 'Test the shop', status: 'idle', created_at: AT, updated_at: AT,
  messages: [say(1, 'Test shop.com', null, 'user')], waiting_for: null, draft: null, thinking: false, jobs: [], crawl_job_id: null,
  proposed_ids: [], run_ids: [], failed_count: 0, documents: [], ...more,
});
const job = (more = {}) => ({
  id: 50, project_id: 1, user_id: 1, job_type: 'website_crawl', status: 'running', progress_percent: 40, current_step: 'Opened /cart',
  celery_task_id: null, result_reference: null, error_details: null, started_at: AT, completed_at: null, created_at: AT, updated_at: AT, ...more,
});

const passed = { id: 1, test_run_id: 90, test_case_id: 11, test_title: '[FE-1] Search works', status: 'passed', artifacts: [], executed_at: AT };
const failed = { id: 2, test_run_id: 90, test_case_id: 12, test_title: '[FE-2] Coupon works', status: 'failed', explanation: 'The total stayed the same.', artifacts: [], executed_at: AT };

describe('Conversations', () => {
  let current: ReturnType<typeof session>;
  let tests: unknown[];
  let results: unknown[];
  let notes: unknown;
  /** What the running test does now, where it differs from the usual. */
  let liveStep: Record<string, unknown>;
  let sent: { method: string; url: string; body: unknown }[];
  /** What the server answers to the next thing the user does. */
  let answer: () => Response | Promise<Response>;

  beforeEach(() => {
    current = session();
    tests = [];
    results = [passed, failed];
    notes = null;
    liveStep = {};
    Object.assign(URL, { createObjectURL: () => 'blob:live', revokeObjectURL: () => undefined });
    sent = [];
    answer = () => json(current);
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url.endsWith('/ai/models')) {
        const claude = { id: 'anthropic:opus', provider: 'Anthropic', label: 'Claude Opus 5.6', hint: '', available: true };
        return json({ models: [claude, { ...claude, id: 'openai:luna', provider: 'OpenAI', label: 'GPT-6 Luna' }], automatic: ['Google'] });
      }
      if (method !== 'GET') {
        let body: unknown = init?.body;
        try {
          body = JSON.parse(String(init?.body));
        } catch {
          // a file, or nothing
        }
        sent.push({ method, url, body });
        if (method === 'DELETE' && url.endsWith('/sessions/7')) return new Response(null, { status: 204 });
        if (url.endsWith('/auth-profiles/frontend')) return json({ id: 3, name: 'Test account' }, 201);
        if (url.endsWith('/code/upload')) return json({ upload_id: 'a'.repeat(32), size_bytes: 3 }, 201);
        return answer();
      }
      if (url.endsWith('/chat/sessions/7')) return json(current);
      if (url.includes('/chat/sessions?')) return json([current]);
      if (url.endsWith('/chat/sessions/8')) return json({ detail: 'Conversation not found' }, 404);
      if (url.endsWith('/v1/projects')) return json([project]);
      if (url.endsWith('/v1/projects/1')) return json(project);
      if (url.includes('/projects/1/test-cases')) return json(tests);
      if (url.endsWith('/code/options'))
        return json({ folders_allowed: false, ai_available: true, ai_may_keep_code: true, max_upload_bytes: 1000 });
      if (url.endsWith('/jobs/51/live-film')) return new Response(`{"size": 1, "test_case_id": ${liveStep.test_case_id ?? 12}}\nx`);
      if (url.includes('/jobs/51/live-step')) return json({ test_case_id: 12, title: 'Coupon works', step: 2, steps: 2, label: 'Click: Apply', url: 'https://staging.shop.com/cart', seconds: 2,
          log: [{ step: 1, status: 'passed', at: 0, ms: 700, url: '' }], network: [{ method: 'GET', url: 'https://staging.shop.com/api/cart', status: 500, kind: 'fetch' }], console: ['price is undefined'], ...liveStep,
        });
      if (url.endsWith('/exploration-notes')) return json(notes);
      if (/test-cases\/\d+\/results/.test(url)) return json(results);
      if (url.endsWith('/runs/90')) {
        return json({ id: 90, project_id: 1, module_type: 'frontend', status: 'completed', total_tests: 2, passed_tests: 1, failed_tests: 1, error_tests: 0, created_at: AT });
      }
      if (url.endsWith('/runs/90/results')) {
        return json(results);
      }
      return json([]);
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  const open = (path = '/chat/7') =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>,
    );
  const last = () => sent[sent.length - 1];

  it('starts a conversation from the address of a website', async () => {
    current = session({ project_id: null, project_name: null, waiting_for: 'setup', status: 'waiting', draft });
    open('/');
    expect(await screen.findByRole('heading', { name: 'What should we test?' })).toBeTruthy();
    const field = screen.getByRole('textbox', { name: 'Message' });
    expect((screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(field, { target: { value: 'Test shop.com' } });
    fireEvent.keyDown(field, { key: 'Enter', shiftKey: true });
    expect(sent).toHaveLength(0);
    fireEvent.keyDown(field, { key: 'Enter' });
    expect(await screen.findByText('Ready to create Shop')).toBeTruthy();
    expect(last()).toMatchObject({ method: 'POST', body: { text: 'Test shop.com', project_id: null } });
  });

  it('lets the AI model be chosen before there is a project', async () => {
    current = session({ project_id: null, project_name: null, waiting_for: 'setup', status: 'waiting', draft, ai_model: 'anthropic:opus' });
    open('/');
    fireEvent.click(await screen.findByRole('button', { name: 'AI model: Automatic' }));
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Claude Opus 5.6' }));
    expect(screen.getByRole('button', { name: 'AI model: Claude Opus 5.6' })).toBeTruthy();
    const field = screen.getByRole('textbox', { name: 'Message' });
    fireEvent.change(field, { target: { value: 'Test shop.com' } });
    fireEvent.keyDown(field, { key: 'Enter' });
    expect(await screen.findByText('Ready to create Shop')).toBeTruthy();
    expect(last()).toMatchObject({ method: 'POST', body: { text: 'Test shop.com', project_id: null, ai_model: 'anthropic:opus' } });
    fireEvent.click(await screen.findByRole('button', { name: 'AI model: Claude Opus 5.6' }));
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'GPT-6 Luna' }));
    await waitFor(() => expect(last()).toMatchObject({ method: 'PATCH', body: { ai_model: 'openai:luna' } }));
  });

  it('shows a message at once, answers with formatted text and offers what to say next', async () => {
    current = session();
    open();
    const field = await screen.findByRole('textbox', { name: 'Message' });
    let arrive = (_: Response) => {};
    answer = () => new Promise<Response>((done) => (arrive = done));
    fireEvent.change(field, { target: { value: 'What matters most?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    const log = screen.getByRole('log');
    expect(within(log).getByText('What matters most?')).toBeTruthy();
    expect(within(log).getByRole('status', { name: 'WebTester is writing' })).toBeTruthy();
    expect((field as HTMLTextAreaElement).value).toBe('');

    current = session({
      messages: [
        say(1, 'Test shop.com', null, 'user'), say(2, 'What matters most?', null, 'user'),
        say(3, 'The **checkout**:\n- pay with `SAVE10`\n- <b>address</b> [here](http://x.y)', { type: 'choices', options: [{ label: 'Test the checkout', text: 'Test the checkout' }] }),
      ],
    });
    await waitFor(() => expect(sent).toHaveLength(1));
    await act(async () => arrive(json(current)));
    expect((await within(log).findByText('checkout')).tagName).toBe('STRONG');
    expect(within(log).getAllByRole('listitem').map((l) => l.textContent)).toEqual(['pay with SAVE10', '<b>address</b> [here](http://x.y)']);
    expect(within(log).queryByRole('link')).toBeNull();
    expect(within(log).queryByRole('status')).toBeNull();
    answer = () => json(current);
    fireEvent.click(within(log).getByRole('button', { name: 'Test the checkout' }));
    await waitFor(() => expect(last().body).toEqual({ text: 'Test the checkout' }));
  });

  it('gives a message back that did not arrive, and stops an answer', async () => {
    open();
    const field = (await screen.findByRole('textbox', { name: 'Message' })) as HTMLTextAreaElement;
    answer = () => json({ detail: 'I am still answering your last message.' }, 409);
    fireEvent.change(field, { target: { value: 'Hello' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByText('I am still answering your last message.')).toBeTruthy();
    expect(field.value).toBe('Hello');

    answer = () => json(session({ thinking: true, status: 'working' }));
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    const stop = await screen.findByRole('button', { name: 'Stop the answer' });
    answer = () => json(session({ messages: [say(5, 'I stopped. What should I do instead?')] }));
    fireEvent.click(stop);
    expect(await screen.findByText(/I stopped/)).toBeTruthy();
    expect(last().url).toContain('/chat/sessions/7/stop');
    expect(screen.getByRole('button', { name: 'Send' })).toBeTruthy();
  });

  it('creates the project only after the user says which site it is', async () => {
    current = session({ project_id: null, project_name: null, waiting_for: 'setup', status: 'waiting', draft });
    open();
    fireEvent.click((await screen.findAllByRole('button', { name: 'Create Project' }))[0]);
    expect((await screen.findByRole('alert')).textContent).toContain('Choose this first');
    expect(sent).toHaveLength(0);

    fireEvent.change(screen.getByLabelText('Which site is this?'), { target: { value: 'production' } });
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'My shop' } });
    answer = () => json(session({ status: 'working', jobs: [job()], crawl_job_id: 50, messages: [say(2, 'Exploring the website', { type: 'job', job_id: 50, job_type: 'website_crawl' })] }));
    fireEvent.click(screen.getAllByRole('button', { name: 'Create Project' })[0]);
    // The page moves on to the exploration by itself.
    await waitFor(() => expect(screen.getByRole('tab', { name: /Exploration/ }).getAttribute('aria-selected')).toBe('true'));
    expect(last().url).toContain('/chat/sessions/7/create-project');
    expect(last().body).toMatchObject({ name: 'My shop', environment_type: 'production', base_url: 'https://shop.com' });
    expect((screen.getByRole('img', { name: 'The page that was opened last' }) as HTMLImageElement).src).toContain('/jobs/50/live-view');
    expect(screen.getAllByText('Opened /cart').length).toBeGreaterThan(0);
  });

  it('saves a test account outside the conversation', async () => {
    current = session({ waiting_for: 'account', status: 'waiting' });
    open();
    fireEvent.change(await screen.findByLabelText('Username or email'), { target: { value: 'qa@shop.com' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Test Account' }));
    await waitFor(() => expect(last().url).toContain('/account?added=true'));
    expect(sent[0].url).toContain('/projects/1/auth-profiles/frontend');
    expect(sent.filter((s) => s.url.includes('/chat/')).some((s) => JSON.stringify(s.body ?? '').includes('secret-1'))).toBe(false);
  });

  it('takes a login inside the answer that asks for it, and goes on', async () => {
    current = session({ messages: [say(1, 'log in and run', null, 'user'), say(2, 'I need a login first.', { type: 'choices', options: [], screens: ['add_login', 'live_login'] })] });
    open();
    const card = within(await screen.findByRole('list', { name: 'Do it here' }));
    expect(card.getByRole('button', { name: /Log in yourself/ })).toBeTruthy();
    fireEvent.change(card.getByLabelText('Username or email'), { target: { value: 'qa@shop.com' } });
    fireEvent.change(card.getByLabelText('Password'), { target: { value: 'secret-1' } });
    fireEvent.click(card.getByRole('button', { name: 'Save Test Account' }));
    await waitFor(() => expect(last().url).toContain('/chat/sessions/7/login'));
    expect(sent[0].url).toContain('/projects/1/auth-profiles/frontend');
    expect(JSON.stringify(sent.filter((s) => s.url.includes('/chat/')))).not.toContain('secret-1');
  });

  it('opens screens and forms from an answer, also from an older one', async () => {
    const screens = ['behavior', 'schedule', 'add_login', 'from_the_future'];
    current = session({ messages: [say(1, 'Here it is.', { type: 'choices', options: [], screens }), say(2, 'thanks', null, 'user')] });
    open();
    const card = within(await screen.findByRole('list', { name: 'Do it here' }));
    expect(card.getAllByRole('listitem')).toHaveLength(3);
    expect(card.queryByLabelText('Password')).toBeNull(); // folded up in an older answer
    fireEvent.click(card.getByRole('button', { name: /Login for the website/ }));
    expect(card.getByLabelText('Password')).toBeTruthy();
    fireEvent.click(card.getByRole('button', { name: /Run Behavior/ }));
    expect(await screen.findByRole('tab', { name: /Run Behavior/ })).toBeTruthy();
    fireEvent.click(card.getByRole('button', { name: /Schedule the tests/ }));
    expect(within(await screen.findByRole('dialog', { name: 'New schedule' })).getByLabelText('How often')).toBeTruthy();
  });

  it('runs exactly the ticked tests, and asks before tests that change data', async () => {
    current = session({ waiting_for: 'plan', status: 'waiting', proposed_ids: [11, 12, 13] });
    tests = [testCase(11, 'Search works'), testCase(12, 'Coupon works'), testCase(13, 'Place an order', { is_destructive: true }), testCase(5, 'Old test', { approval_status: 'approved' })];
    open();
    // New tests are ticked, the one that changes data is not.
    expect(await screen.findByRole('button', { name: 'Run 2 Tests' })).toBeTruthy();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Coupon works' }));
    fireEvent.click(screen.getByRole('button', { name: 'Run 1 Test' }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(last()).toMatchObject({ body: { test_case_ids: [11], run: true, confirm_destructive: false } });

    await waitFor(() => expect((screen.getByRole('checkbox', { name: 'Place an order' }) as HTMLInputElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Place an order' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Run 2 Tests' }));
    const dialog = await screen.findByRole('dialog', { name: 'These tests change data' });
    expect(sent).toHaveLength(1);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Run' }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(last()).toMatchObject({ body: { test_case_ids: [11, 13], confirm_destructive: true } });
  });

  it('shows the way of a running test through the pages, and the test itself with its browser', async () => {
    tests = [
      testCase(11, 'Search works'),
      testCase(12, 'Coupon works', { structured_definition: { start_url: '/', steps: [{ action: 'navigate', url: '/cart' }, { action: 'click', text: 'Apply' }] } }),
      testCase(13, 'Menu opens'),
    ];
    results = [passed];
    current = session({
      status: 'working', run_ids: [90], activity: 'Running 3 tests',
      jobs: [job({ id: 51, job_type: 'frontend_execution', current_step: '1 of 3 test(s) finished', test_case_ids: [11, 12, 13], result_reference: { run_id: 90 } })],
    });
    open();
    // The live browser is what is seen first; the map is one click away.
    expect((await screen.findByAltText('What the test sees now')).getAttribute('src')).toBe('blob:live');
    fireEvent.click(screen.getByRole('button', { name: 'Page map' }));
    const now = await screen.findByRole('region', { name: 'Running now' });
    expect(await within(now).findByText(/^Step 2 of 2:/)).toBeTruthy();
    const map = screen.getByRole('group', { name: 'Map of the pages' });
    expect(within(map).getAllByRole('figure').map((f) => f.querySelector('figcaption span')?.textContent)).toEqual(['/', '/cart']);
    expect(screen.getAllByText('Running 3 tests').length).toBeGreaterThan(1); // the head and the sidebar
    expect(screen.getByText(/1 of 3 done/)).toBeTruthy();

    fireEvent.click(within(now).getByRole('button', { name: 'Watch Live' }));
    expect(screen.queryByRole('region', { name: 'Running now' })).toBeNull();
    expect(screen.getByRole('heading', { name: 'Coupon works' })).toBeTruthy();
    expect(await screen.findByAltText('What the test sees now')).toBeTruthy();
    const steps = within(screen.getByRole('list', { name: 'Steps' })).getAllByRole('listitem');
    expect(within(steps[0]).getByRole('img', { name: 'Worked' })).toBeTruthy();
    expect(steps[1].getAttribute('aria-current')).toBe('step');
    fireEvent.click(screen.getByRole('tab', { name: 'Network 1' }));
    expect(screen.getByText('https://staging.shop.com/api/cart')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: 'Console 1' }));
    expect(screen.getByText('price is undefined')).toBeTruthy();

    // The test ends and the next one begins: the view goes on by itself, with the same part open.
    const strip = screen.getByRole('group', { name: 'Tests of this run' });
    const names = () => within(strip).getAllByRole('button').map((b) => b.textContent);
    expect(names()).toEqual(['Search works', 'Coupon works', 'Menu opens']); // the order of the run
    liveStep = { phase: 'ended', label: 'Checking the result' };
    expect(await screen.findByText('Test finished')).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Coupon works' })).toBeTruthy();
    results = [passed, failed];
    liveStep = { test_case_id: 13, title: 'Menu opens', phase: 'opening', label: 'Opening the browser', step: 0, log: [], console: [], network: [] };
    expect(await screen.findByRole('heading', { name: 'Menu opens' })).toBeTruthy();
    expect(screen.getByText('Test 3 of 3')).toBeTruthy();
    expect(screen.getByRole('tab', { name: 'Console 0' }).getAttribute('aria-selected')).toBe('true');
    expect(names()).toEqual(['Search works', 'Coupon works', 'Menu opens']);

    // A test that was clicked stays, until Back to Live.
    fireEvent.click(within(strip).getByRole('button', { name: /Search works/ }));
    expect(screen.getByRole('heading', { name: 'Search works' })).toBeTruthy();
    fireEvent.click(await screen.findByRole('button', { name: 'Back to Live' }));
    expect(screen.getByRole('heading', { name: 'Menu opens' })).toBeTruthy();
  });

  it('moves from a test tab to the run when the run goes on to the next test', async () => {
    tests = [testCase(12, 'Coupon works'), testCase(13, 'Menu opens')];
    results = [];
    current = session({
      status: 'working', run_ids: [90],
      jobs: [job({ id: 51, job_type: 'frontend_execution', test_case_ids: [12, 13], result_reference: { run_id: 90 } })],
    });
    open('/chat/7?tab=test&run=90&test=12');
    expect(await screen.findByAltText('What the test sees now')).toBeTruthy();
    liveStep = { test_case_id: 13, title: 'Menu opens', step: 1 };
    expect(await screen.findByRole('group', { name: 'Tests of this run' })).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Menu opens' })).toBeTruthy();
  });

  it('asks before it starts tests that were asked for in a message', async () => {
    tests = [testCase(11, 'Search works', { approval_status: 'approved' })];
    current = session({ status: 'waiting', waiting_for: 'run', ready_ids: [11], activity: 'Run ready to start' });
    open();
    const card = await screen.findByRole('region', { name: 'Ready to run 1 test' });
    expect(screen.getAllByText('Run ready to start').length).toBeGreaterThan(0);
    answer = () => json({ detail: 'Something is still running.' }, 409);
    fireEvent.click(within(card).getByRole('button', { name: 'Run' }));
    expect(await screen.findByText('Something is still running.')).toBeTruthy();
    expect(last()).toMatchObject({ method: 'POST', url: expect.stringMatching(/sessions\/7\/run$/) });
    answer = () => json(session());
    fireEvent.click(within(card).getByRole('button', { name: 'Not Now' }));
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Ready to run 1 test' })).toBeNull());
    expect(last()).toMatchObject({ method: 'DELETE', url: expect.stringMatching(/sessions\/7\/run$/) });
  });

  it('keeps the steps of finished work, folded up', async () => {
    current = session({
      messages: [say(2, 'Explored the website', { type: 'job', job_id: 50, job_type: 'website_crawl', steps: [{ text: 'Opened /cart', state: 'ok' }, { text: 'Opened /old', state: 'wrong' }] })],
    });
    open();
    const line = await screen.findByRole('button', { name: /Explored the website/ });
    expect(line.textContent).toContain('2 steps');
    expect(screen.queryByText('Opened /old')).toBeNull();
    fireEvent.click(line);
    expect(within(screen.getByText('Opened /old').closest('li') as HTMLElement).getByRole('img', { name: 'Did not work' })).toBeTruthy();
  });

  it('shows what the exploration found, in depth', async () => {
    notes = {
      explored_at: AT, pages: 4, behind_login: 1, has_explanation: true,
      sections: [
        { title: 'What this app is', items: ['A shop for **tea**.'], by_ai: true },
        { title: 'Possible problems', items: ['`/orders/9` answers with an error page.'], by_ai: false },
      ],
    };
    open('/chat/7?tab=exploration');
    const card = await screen.findByRole('region', { name: 'Exploration notes' });
    expect(within(card).getByRole('heading', { name: 'Shop — notes' })).toBeTruthy();
    expect(within(card).getAllByText('Written by AI')).toHaveLength(1);
    expect(within(card).getByText('/orders/9').tagName).toBe('CODE');
    fireEvent.click(within(card).getByRole('button', { name: 'Show More' }));
    expect(within(card).getByRole('button', { name: 'Show Less' })).toBeTruthy();
    expect(within(screen.getByRole('region', { name: 'Code' })).getByText(/No repository yet/)).toBeTruthy();
    fireEvent.click(within(card).getByRole('button', { name: 'Explain Again' }));
    await waitFor(() => expect(last().body).toEqual({ text: '/setup' }));
  });

  it('shows the run and explains the failures', async () => {
    current = session({ run_ids: [90], failed_count: 1, messages: [say(3, '1 of 2 tests passed.', { type: 'run', run_ids: [90], total: 2, passed: 1, failed: 1, blocked: 0 })] });
    open();
    expect(await screen.findByText('1 of 2 passed')).toBeTruthy();
    expect(await screen.findByText('The total stayed the same.')).toBeTruthy();
    expect(screen.getByText('Test failed')).toBeTruthy();
    // The failed test is open; the others are one click away.
    const picks = within(screen.getByRole('group', { name: 'Tests of this run' }));
    expect(picks.getByRole('button', { name: /Coupon works/ }).getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(picks.getByRole('button', { name: /Search works/ }));
    expect(await screen.findByText('Test passed')).toBeTruthy();

    answer = () =>
      json(session({
        run_ids: [90],
        messages: [say(4, '1 failure is a problem in the website.', {
          type: 'failures', prompt: 'Fix the coupon',
          items: [
            { result_id: 2, run_id: 90, module: 'frontend', test_case_id: 12, title: 'Coupon works', target: '/', verdict: 'app', cause: 'The coupon is ignored', reason: 'The total does not change.', fix: 'Subtract the discount.', places: 'cart.py:9', bug_id: 70, by_ai: true },
            { result_id: 3, run_id: 90, module: 'frontend', test_case_id: 13, title: 'Menu opens', target: '/', verdict: 'test', cause: 'It clicks a missing button', reason: 'The button has another name.', fix: '', places: '', bug_id: null, by_ai: true },
          ],
        })],
      }));
    fireEvent.click(screen.getByRole('button', { name: 'Look at the Failures' }));
    expect(await screen.findByText('Website is wrong')).toBeTruthy();
    expect(last().url).toContain('/chat/sessions/7/failures');
    expect(screen.getByText('cart.py:9')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Open bug report' }).getAttribute('href')).toBe('/chat/7?tab=bugs&bug=70');
    fireEvent.click(screen.getByRole('button', { name: 'Write this test again' }));
    await waitFor(() => expect(last().url).toContain('/messages'));
    expect((last().body as { text: string }).text).toMatch(/^\/plan Write the test "Menu opens" again/);
  });

  it('shows a test with its recording, timeline and code, lets it be changed, and asks the agent about it', async () => {
    const steps = [{ action: 'navigate', url: '/cart' }, { action: 'fill', selector: '#code', value: 'SAVE10', target_description: 'coupon field', alternative_selectors: ['.code'] }, { action: 'assert_text', selector: '#total', expected_text: '9.00' }];
    tests = [testCase(12, 'Coupon works', { approval_status: 'approved', structured_definition: { test_case_id: 'FE-002', steps, script_by: 'ai', script: 'page.locator("#code").fill("SAVE10")' } })];
    results = [{
      ...failed, step_outcomes: ['passed', 'passed', 'failed'], artifacts: [{ id: 5, artifact_type: 'video' }], console_errors: [{ message: 'price is undefined', timestamp: '2026-12-31T10:00:03Z' }],
      response_snapshot: {
        captured_responses: [{ method: 'GET', url: 'https://staging.shop.com/cart', status: 200, timestamp: '2026-12-31T10:00:01Z' }],
        timing_breakdown: { started_at: '2026-12-31T10:00:00Z', step_timings: [{ step: 1, duration_ms: 1500, at_ms: 500 }, { step: 2, duration_ms: 300, at_ms: 2000 }, { step: 3, duration_ms: 900, at_ms: 2800 }] },
      },
    }];
    current = session({ run_ids: [90] });
    open();
    expect(await screen.findByLabelText('Recording of the test')).toBeTruthy();
    const line = within(screen.getByRole('list', { name: 'Timeline' }));
    expect(line.getByRole('button', { name: /^Step 3/ }).getAttribute('aria-current')).toBe('step'); // where it went wrong
    fireEvent.click(line.getByRole('button', { name: 'Step 2, 0.8 seconds' }));
    const film = screen.getByLabelText('Recording of the test') as HTMLVideoElement;
    expect(film.currentTime).toBe(2);
    // At the very end, where a failed last step is shown, playing starts over.
    Object.defineProperty(film, 'duration', { value: 2.2, configurable: true });
    const play = vi.spyOn(film, 'play').mockResolvedValue(undefined);
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    expect(film.currentTime).toBe(0);
    expect(play).toHaveBeenCalled();
    expect(screen.getByRole('img', { name: 'Network: 1 moments' })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Code' }));
    const code = screen.getByLabelText('Code of the test').textContent;
    expect(code).toBe('page.locator("#code").fill("SAVE10")'); // as the server says it, which is what runs
    expect(screen.getByText(/^Written by the AI\. /)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));

    answer = () => json({ ...(tests[0] as object), approved_at: '2027-01-02T10:00:00Z', structured_definition: { test_case_id: 'FE-002', steps: [steps[0], { ...steps[1], value: 'SAVE20' }, steps[2]] } });
    fireEvent.click(screen.getByRole('button', { name: 'Edit step 2' }));
    fireEvent.change(screen.getByLabelText('Text'), { target: { value: 'SAVE20' } });
    fireEvent.click(within(screen.getByRole('form', { name: 'Step 2' })).getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('button', { name: 'Edit step 2' })).toBeTruthy();
    expect(last()).toMatchObject({ method: 'PATCH', url: expect.stringMatching(/test-cases\/12$/), body: { structured_definition: { steps: [steps[0], { ...steps[1], value: 'SAVE20' }, steps[2]] } } });
    expect(screen.getByText(/changed after this run/)).toBeTruthy(); // and it needs no approval

    fireEvent.click(screen.getByRole('button', { name: 'Create Bug Ticket' }));
    expect(await screen.findByRole('menuitem', { name: 'Copy as a ticket' })).toBeTruthy();
    answer = () => json(session({ run_ids: [90] }));
    fireEvent.click(screen.getByRole('button', { name: 'Find the Cause' }));
    await waitFor(() => expect(last()).toMatchObject({ url: expect.stringMatching(/\/messages$/), body: { text: 'Why did the test "Coupon works" fail? Find the cause.' } }));
  });

  it('follows the work without a click, and stops asking when it is done', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    current = session({ status: 'working', jobs: [job()], crawl_job_id: 50, messages: [say(2, 'Exploring the website', { type: 'job', job_id: 50, job_type: 'website_crawl' })] });
    open();
    await screen.findByRole('tab', { name: /Exploration/ });
    current = session({ messages: [say(2, 'Exploring the website', { type: 'job', job_id: 50, job_type: 'website_crawl' }), say(3, 'I found 4 pages.')] });
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(await screen.findByText('I found 4 pages.')).toBeTruthy();
    const calls = () => vi.mocked(fetch).mock.calls.filter(([u]) => String(u).endsWith('/chat/sessions/7')).length;
    const before = calls();
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(calls()).toBe(before);
  });

  it('completes commands and keeps a message that could not be sent', async () => {
    open();
    const field = (await screen.findByRole('textbox', { name: 'Message' })) as HTMLTextAreaElement;
    fireEvent.change(field, { target: { value: '/fa' } });
    fireEvent.keyDown(field, { key: 'Enter' });
    expect(field.value).toBe('/failures');
    expect(sent).toHaveLength(0);
    answer = () => json({ detail: 'I am still answering your last message.' }, 409);
    fireEvent.keyDown(field, { key: 'Enter' });
    expect(await screen.findByText('I am still answering your last message.')).toBeTruthy();
    expect(field.value).toBe('/failures');
  });

  it('asks before the AI may read the code, and deletes only the conversation', async () => {
    const click = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(function (this: HTMLInputElement) {
      if (this.type !== 'file') return;
      Object.defineProperty(this, 'files', { value: [new File(['zip'], 'shop.zip')] });
      this.onchange?.(new Event('change'));
    });
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Attach' , expanded: false }));
    fireEvent.click(screen.getByRole('button', { name: 'Attach code (ZIP)' }));
    const dialog = await screen.findByRole('dialog', { name: 'Attach code' });
    fireEvent.click(within(dialog).getByText('ZIP file'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Choose ZIP' }));
    click.mockRestore();
    const consent = (await within(dialog).findByRole('checkbox', { name: /The AI may read the code/ })) as HTMLInputElement;
    expect(consent.checked).toBe(false);
    fireEvent.click(consent);
    expect(within(dialog).getByText(/can keep what they receive/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Read the Code' }));
    await waitFor(() => expect(last().url).toContain('/chat/sessions/7/code'));
    expect(last().body).toMatchObject({ source_name: 'shop.zip', use_ai: true });

    fireEvent.click(screen.getByRole('button', { name: 'Delete conversation' }));
    fireEvent.click(within(await screen.findByRole('dialog', { name: 'Delete this conversation?' })).getByRole('button', { name: 'Delete' }));
    expect(await screen.findByRole('heading', { name: 'Shop' })).toBeTruthy(); // the start page of the project
    expect(last()).toMatchObject({ method: 'DELETE' });
  });

  it('says so when a conversation does not exist', async () => {
    open('/chat/8');
    expect(await screen.findByText('This conversation does not exist')).toBeTruthy();
  });
});
