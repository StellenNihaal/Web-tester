import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../../api/client';
import { GenerateTests } from './GenerateTests';
import { renderPanel } from './renderPanel';

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
const AT = '2026-12-31T10:00:00Z';
const batch = { id: 4, number: 2, start_url: 'https://shop.com', page_count: 3, test_case_count: 0, page_categories: {}, created_at: AT };
const pages = [
  { id: 1, label: '/login', category: 'authentication' },
  { id: 2, label: '/signup', category: 'authentication' },
  { id: 3, label: '/pricing', category: 'pricing' },
];

describe('Write new tests', () => {
  let sent: { url: string; body: unknown }[];
  let answer: Record<string, unknown>;

  beforeEach(() => {
    sent = [];
    answer = { status: 'completed', result_reference: { generated_count: 2, note: 'The AI did not answer for 1 page', auto_run: { test_count: 1 } } };
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (init?.method === 'POST') {
        sent.push({ url, body: JSON.parse(String(init.body)) });
        const kind = url.includes('backend') ? 'backend' : 'frontend';
        return json({ id: 81, project_id: 1, user_id: 1, job_type: `${kind}_test_generation`, progress_percent: 100, created_at: AT, updated_at: AT, ...answer });
      }
      return json([]);
    });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });
  const write = () => fireEvent.click(screen.getByRole('button', { name: 'Write Tests' }));

  it('names the ticked pages only when some are left out', async () => {
    const onTests = vi.fn();
    renderPanel(<GenerateTests module="frontend" projectId={1} targets={pages} batch={batch} onTests={onTests} />);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Login & sign-up (2)' }));
    fireEvent.change(screen.getByLabelText('How many (1–50)'), { target: { value: '70' } });
    fireEvent.change(screen.getByLabelText('What to focus on (optional)'), { target: { value: 'wrong passwords' } });
    write();
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].url).toContain('/projects/1/jobs/generate-frontend');
    expect(sent[0].body).toEqual({ max_cases: 50, focus: 'Focus on routes: /login, /signup | wrong passwords', crawl_batch_id: 4 });

    // What the user should know about the result, and the way to it.
    expect(await screen.findByText(/The AI did not answer for 1 page\. 1 of them started by themselves\./)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'See Test Cases' }));
    expect(onTests).toHaveBeenCalled();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Pricing (1)' }));
    fireEvent.change(screen.getByLabelText('What to focus on (optional)'), { target: { value: '' } });
    write();
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1].body).toEqual({ max_cases: 50, crawl_batch_id: 4 }); // all ticked is no choice
  });

  it('writes API tests, and says why when it fails', async () => {
    answer = { status: 'failed', error_details: 'No AI key is set.' };
    renderPanel(<GenerateTests module="backend" projectId={1} targets={[{ id: 1, label: 'GET /users', category: '' }]} onTests={vi.fn()} />);
    write();
    expect(await screen.findByText('No AI key is set.')).toBeTruthy();
    expect(sent[0].url).toContain('/jobs/generate-backend');
  });

  it('cannot start while there is nothing to write tests for', () => {
    renderPanel(<GenerateTests module="backend" projectId={1} targets={[]} onTests={vi.fn()} />);
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Write Tests' }).disabled).toBe(true);
    expect(screen.getByText(/There are no endpoints yet/)).toBeTruthy();
  });
});
