import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_STORAGE_KEY } from '../api/client';
import App from '../App';

const SITE = 'https://shop.example.com';

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const summary = (id: number, score: number) => ({
  id,
  project_id: 1,
  crawl_batch_id: 40,
  score,
  pages_checked: 2,
  high_count: 1,
  medium_count: 1,
  low_count: 0,
  created_at: '2026-12-17T10:00:00Z',
});

const report = (id: number, score: number) => ({
  ...summary(id, score),
  results: {
    problems: [
      {
        code: 'title_missing',
        area: 'Title and description',
        severity: 'high',
        title: 'Page has no title',
        why: 'Google makes one up.',
        fix: 'Add a title.',
        pages: [{ url: `${SITE}/a`, detail: '' }],
      },
      {
        code: 'image_alt_missing',
        area: 'Images',
        severity: 'medium',
        title: 'Images have no description',
        why: 'Google cannot know what they show.',
        fix: 'Add an alt text.',
        pages: Array.from({ length: 7 }, (_, i) => ({ url: `${SITE}/p${i}`, detail: '2 image(s)' })),
      },
    ],
    pages: [
      { url: `${SITE}/p0`, title: 'Home', status: 200, load_ms: 1200, score: 90, problem_count: 1 },
      { url: `${SITE}/a`, title: '', status: 200, load_ms: null, score: 70, problem_count: 1 },
    ],
    notes: ['3 page(s) need a login, so Google cannot see them. They were skipped.'],
    suggestions: [{ url: `${SITE}/a`, title: 'A better title', description: 'A better description.' }],
  },
});

const batch = {
  id: 40,
  number: 2,
  start_url: SITE,
  page_count: 12,
  test_case_count: 0,
  page_categories: {},
  created_at: '2026-12-17T09:00:00Z',
};

const job = {
  id: 900,
  project_id: 1,
  user_id: 1,
  job_type: 'seo_check',
  status: 'queued',
  progress_percent: 0,
  current_step: 'Queued',
  celery_task_id: null,
  result_reference: null,
  error_details: null,
  started_at: null,
  completed_at: null,
  created_at: '2026-12-17T10:00:00Z',
  updated_at: '2026-12-17T10:00:00Z',
};

const crawlJob = { ...job, id: 899, job_type: 'website_crawl' };

describe('SEO Testing', () => {
  let reports: ReturnType<typeof report>[];
  let batches: (typeof batch)[];
  let posted: unknown[];
  let downloads: string[];
  let jobNow: Record<string, unknown>;
  let crawlNow: Record<string, unknown>;
  let active: unknown[];

  beforeEach(() => {
    reports = [report(8, 64)];
    batches = [batch];
    posted = [];
    downloads = [];
    jobNow = job;
    crawlNow = crawlJob;
    active = [];
    window.sessionStorage.setItem(AUTH_STORAGE_KEY, 'tester@example.com');
    URL.createObjectURL = vi.fn(() => 'blob:seo');
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith('/jobs/seo-check')) {
        posted.push(JSON.parse(String(init?.body)));
        return json(job, 202);
      }
      if (url.endsWith('/jobs/discover')) {
        posted.push(JSON.parse(String(init?.body)));
        return json(crawlJob, 202);
      }
      if (url.endsWith('/jobs/active')) return json(active);
      if (url.endsWith('/api/v1/jobs/899')) return json(crawlNow);
      if (url.endsWith('/cancel')) return json({ ...job, status: 'cancelled' });
      if (url.endsWith('/api/v1/jobs/900')) return json(jobNow);
      if (url.includes('/seo/reports/') && url.includes('/export')) {
        downloads.push(url);
        return new Response('file');
      }
      if (url.endsWith('/seo/reports')) return json(reports);
      const one = reports.find((r) => url.endsWith(`/seo/reports/${r.id}`));
      if (one) return json(one);
      if (url.endsWith('/frontend/crawl-batches')) return json(batches);
      if (url.endsWith('/api/api/v1/projects')) {
        return json([{ id: 1, name: 'Shop', base_url: SITE, environment_type: 'staging', allowed_domains: [] }]);
      }
      if (url.endsWith('/api/health')) return json({ status: 'ok', database: 'connected' });
      return json([]);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  const open = () =>
    render(
      <MemoryRouter initialEntries={['/seo-testing?project=1']}>
        <App />
      </MemoryRouter>,
    );

  it('shows the score and every problem with its fix, and filters them', async () => {
    open();
    expect(await screen.findByText('64')).toBeTruthy();
    expect(screen.getByText(/Needs work/)).toBeTruthy();
    expect(screen.getByText(/3 page\(s\) need a login/)).toBeTruthy();

    const images = screen.getByRole('group', { name: 'Images' });
    expect(within(images).getByText('Add an alt text.')).toBeTruthy();
    expect(within(images).getAllByRole('link')).toHaveLength(5);
    fireEvent.click(within(images).getByRole('button', { name: 'Show all 7' }));
    expect(within(images).getAllByRole('link')).toHaveLength(7);

    fireEvent.change(screen.getByLabelText('How serious'), { target: { value: 'high' } });
    expect(screen.queryByRole('group', { name: 'Images' })).toBeNull();
    expect(screen.getByText('Page has no title')).toBeTruthy();
  });

  it('goes from a page to its problems, and shows the AI suggestions separately', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Pages (2)' }));
    // The worst page comes first.
    fireEvent.click(screen.getAllByRole('button', { name: 'Show 1' })[0]);
    expect(screen.getByText('Page has no title')).toBeTruthy();
    expect(screen.queryByText('Images have no description')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Show all pages' }));
    expect(screen.getByText('Images have no description')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'AI suggestions (1)' }));
    expect(screen.getByText('A better title')).toBeTruthy();
  });

  it('downloads the report as PDF and Excel', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'PDF' }));
    await waitFor(() => expect(downloads).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', { name: 'Excel' }));
    await waitFor(() => expect(downloads).toHaveLength(2));
    expect(downloads[0]).toContain('/seo/reports/8/export?format=pdf');
    expect(downloads[1]).toContain('format=xlsx');
  });

  it('starts a check, shows its progress and can cancel it', async () => {
    reports = [];
    open();
    fireEvent.click(await screen.findByLabelText(/Also let AI suggest/));
    fireEvent.click(screen.getByRole('button', { name: 'Run SEO Check' }));
    expect(await screen.findByText('SEO check is running')).toBeTruthy();
    expect(posted).toEqual([{ crawl_batch_id: 40, suggest_texts: true }]);
    expect((screen.getByRole('button', { name: 'Run SEO Check' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByText('SEO check is running')).toBeNull());
  });

  it('opens the new report when the check is done', async () => {
    open();
    await screen.findByText('64');
    fireEvent.click(screen.getByRole('button', { name: 'Run SEO Check' }));
    await screen.findByText('SEO check is running');
    reports = [report(9, 97), ...reports];
    jobNow = { ...job, status: 'completed', progress_percent: 100, result_reference: { seo_report_id: 9 } };
    expect(await screen.findByText('97', {}, { timeout: 5000 })).toBeTruthy();
    // The older report stays reachable.
    fireEvent.change(screen.getByLabelText('SEO report'), { target: { value: '8' } });
    expect(await screen.findByText('64')).toBeTruthy();
  });

  it('crawls first with one click when there is no crawl, then shows the report', async () => {
    batches = [];
    reports = [];
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Crawl & Run SEO Check' }));
    expect(await screen.findByText('Finding the pages')).toBeTruthy();
    expect(posted).toHaveLength(1);
    expect(posted[0]).toMatchObject({ auto_limits: true, auth_mode: 'none', check_seo: true, suggest_texts: false });

    // The server goes on with the check by itself.
    batches = [batch];
    active = [{ ...job, status: 'running' }];
    crawlNow = { ...crawlJob, status: 'completed', result_reference: { pages_discovered: 12, seo_job_id: 900 } };
    expect(await screen.findByText('SEO check is running', {}, { timeout: 5000 })).toBeTruthy();
    expect(posted).toHaveLength(1);
    reports = [report(9, 97)];
    active = [];
    jobNow = { ...job, status: 'completed', result_reference: { seo_report_id: 9 } };
    expect(await screen.findByText('97', {}, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Run SEO Check' })).toBeTruthy();
  }, 15000);

  it('says so when the crawl finds no pages', async () => {
    batches = [];
    reports = [];
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Crawl & Run SEO Check' }));
    await screen.findByText('Finding the pages');
    crawlNow = { ...crawlJob, status: 'completed', result_reference: { pages_discovered: 0 } };
    expect(await screen.findByText(/No pages were found/, {}, { timeout: 5000 })).toBeTruthy();
  }, 10000);
});
