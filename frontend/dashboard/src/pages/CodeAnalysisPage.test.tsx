import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const summary = {
  id: 5, project_id: 1, source_name: 'shop.zip', ai_used: true, files_checked: 12, endpoint_count: 3,
  critical_count: 1, high_count: 0, medium_count: 1, low_count: 0, created_at: '2026-12-31T10:00:00Z',
};
const finding = {
  rule: 'sql_injection', source: 'rule', severity: 'critical', area: 'Security', title: 'Values are put straight into an SQL query',
  why: 'Somebody can read the database.', fix: 'Use placeholders.', file: 'app/db.py', line: 14, code: 'execute(f"...")', fixed_code: '', note: '',
};
const analysis = {
  ...summary,
  results: {
    languages: [{ name: 'Python', files: 12 }], frameworks: ['FastAPI'], notes: ['2 file(s) were left out.'],
    findings: [finding, { ...finding, rule: 'hidden_error', severity: 'medium', area: 'Bugs', title: 'An error is ignored', line: 40 }],
    routes: [{ method: 'POST', path: '/api/orders', kind: 'api', framework: 'FastAPI', file: 'app/orders.py', line: 7, auth_required: true }],
  },
};
const job = {
  id: 900, project_id: 1, user_id: 1, job_type: 'code_analysis', status: 'queued', progress_percent: 0, current_step: 'Queued',
  celery_task_id: null, result_reference: null, error_details: null, started_at: null, completed_at: null,
  created_at: '2026-12-31T10:00:00Z', updated_at: '2026-12-31T10:00:00Z',
};
const bug = {
  id: 70, project_id: 1, test_result_id: 1, module_type: 'backend', title: '[status_code_mismatch] Order', severity: 'high',
  route_or_endpoint: 'POST /api/orders', expected_result: '422', actual_result: '500', status: 'open', created_at: '2026-12-31T10:00:00Z',
  details_json: {
    suggested_fix: {
      source: 'ai', summary: 'Refuse unknown products.', steps: ['Look in the log.'],
      places: [{ file: 'app/orders.py', line: 7, reason: 'answers POST /api/orders' }],
      change: { file: 'app/orders.py', line: 9, original: 'a', fixed: 'b', diff: '--- a/app/orders.py\n+++ b/app/orders.py\n-a\n+b' },
    },
  },
};

describe('Code Analysis', () => {
  let options: Record<string, unknown>;
  let analyses: unknown[];
  let posted: { url: string; body: unknown; type?: string }[];

  beforeEach(() => {
    options = { folders_allowed: false, ai_available: true, ai_may_keep_code: false, max_upload_bytes: 1000 };
    analyses = [summary];
    posted = [];
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (init?.method === 'POST') {
        posted.push({ url, body: init.body, type: (init.headers as Record<string, string>)['Content-Type'] });
        return url.endsWith('/code/upload') ? json({ upload_id: 'abc', size_bytes: 3 }, 201) : json(job, 202);
      }
      if (init?.method === 'DELETE') {
        analyses = [];
        return new Response(null, { status: 204 });
      }
      if (url.endsWith('/code/options')) return json(options);
      if (url.endsWith('/code/analyses')) return json(analyses);
      if (url.endsWith('/code/analyses/5')) return json(analysis);
      if (url.endsWith('/reports/70')) return json(bug);
      if (url.endsWith('/api/api/v1/projects')) {
        return json([{ id: 1, name: 'Shop', base_url: 'https://shop.example.com', environment_type: 'staging', allowed_domains: [] }]);
      }
      return json([]);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  const open = (path = '/code-analysis?project=1') =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>,
    );
  const choose = (file: File) => fireEvent.change(screen.getByLabelText('Code as a ZIP file'), { target: { files: [file] } });

  it('shows likely bugs with their place and fix, and the addresses', async () => {
    open();
    expect(await screen.findByText('Values are put straight into an SQL query')).toBeTruthy();
    expect(screen.getByText('app/db.py:14')).toBeTruthy();
    expect(screen.getAllByText('Use placeholders.').length).toBe(2);
    fireEvent.change(screen.getByLabelText('How serious'), { target: { value: 'medium' } });
    expect(screen.queryByText('Values are put straight into an SQL query')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Addresses (1)' }));
    expect(screen.getByText('app/orders.py:7')).toBeTruthy();
  });

  it('uploads the file as it is and starts the analysis with the chosen options', async () => {
    open();
    await screen.findByText('Values are put straight into an SQL query');
    expect((screen.getByRole('button', { name: 'Analyse Code' }) as HTMLButtonElement).disabled).toBe(true);
    const file = new File(['PK'], 'shop.zip');
    choose(file);
    fireEvent.click(screen.getByLabelText(/Let the AI read the code/));
    fireEvent.click(screen.getByRole('button', { name: 'Analyse Code' }));
    await waitFor(() => expect(posted.length).toBe(2));
    expect(posted[0].body).toBe(file);
    expect(posted[0].type).toBe('application/zip');
    expect(JSON.parse(String(posted[1].body))).toEqual({
      upload_id: 'abc', source_name: 'shop.zip', use_ai: false, generate_tests: true,
    });
    expect(await screen.findByText('Code analysis is running')).toBeTruthy();
  });

  it('leaves the AI off when free models could keep the code, until it is chosen', async () => {
    options = { ...options, ai_may_keep_code: true };
    open();
    const box = (await screen.findByLabelText(/Let the AI read the code/)) as HTMLInputElement;
    expect(box.checked).toBe(false);
    expect(screen.getByText(/train on it/)).toBeTruthy();
    fireEvent.click(box);
    expect(box.checked).toBe(true);
  });

  it('refuses a file that is too big before uploading it', async () => {
    open();
    await screen.findByText('Values are put straight into an SQL query');
    choose(new File(['x'.repeat(1001)], 'shop.zip'));
    fireEvent.click(screen.getByRole('button', { name: 'Analyse Code' }));
    expect(await screen.findByText(/The ZIP file is larger than/)).toBeTruthy();
    expect(posted).toEqual([]);
  });

  it('works without AI, and offers a folder only when the server allows it', async () => {
    options = { folders_allowed: true, ai_available: false, ai_may_keep_code: false, max_upload_bytes: 1000 };
    analyses = [];
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Folder on the server' }));
    fireEvent.change(screen.getByLabelText('Folder'), { target: { value: 'C:/code/shop' } });
    fireEvent.click(screen.getByRole('button', { name: 'Analyse Code' }));
    await waitFor(() => expect(posted.length).toBe(1));
    expect(JSON.parse(String(posted[0].body))).toEqual({ folder: 'C:/code/shop', use_ai: false, generate_tests: false });
  });

  it('deletes a result with its code', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Delete result and code' }));
    await waitFor(() => expect(screen.queryByText('Values are put straight into an SQL query')).toBeNull());
  });

  it('shows the suggested fix of a bug, with its place and change', async () => {
    open('/reports/70');
    expect(await screen.findByText('Refuse unknown products.')).toBeTruthy();
    expect(screen.getByText('app/orders.py:7')).toBeTruthy();
    expect(screen.getByText('+b')).toBeTruthy();
    expect(screen.getByText(/not tested/)).toBeTruthy();
  });
});
