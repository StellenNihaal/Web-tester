import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Download, FileSpreadsheet, Play, Search } from 'lucide-react';
import { listCrawlBatches, type CrawlBatch } from '../api/crawlBatches';
import { enqueueCrawlJob } from '../api/jobsApi';
import type { Project } from '../api/projects';
import { fetchAuthorizedBlob } from '../api/reportsApi';
import {
  enqueueSeoCheckJob,
  getSeoReport,
  listSeoReports,
  type SeoProblem,
  type SeoReport,
  type SeoReportSummary,
  type SeoSeverity,
} from '../api/seoApi';
import { formatDateTime } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { batchLabel } from '../components/testing/grouping';
import { ProjectPicker } from '../components/testing/ProjectPicker';
import { BatchSelect } from '../components/testing/TestCaseGroups';
import { useSelectedProject } from '../components/testing/useSelectedProject';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  ChoiceTabs,
  DataTable,
  EmptyState,
  GroupSection,
  JobProgress,
  LoadingState,
  Notice,
  Select,
  useToast,
  type BadgeTone,
} from '../components/ui';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';

const SEVERITY: Record<SeoSeverity, { label: string; tone: BadgeTone }> = {
  high: { label: 'High', tone: 'red' },
  medium: { label: 'Medium', tone: 'amber' },
  low: { label: 'Low', tone: 'neutral' },
};

const PLACES_SHOWN = 5;

function scoreText(score: number): { word: string; color: string; bar: string } {
  if (score >= 90) return { word: 'Good', color: 'text-emerald-700', bar: 'bg-emerald-500' };
  if (score >= 70) return { word: 'Can be better', color: 'text-amber-700', bar: 'bg-amber-400' };
  return { word: 'Needs work', color: 'text-red-700', bar: 'bg-red-500' };
}

function PageLink({ url }: { url: string }) {
  return (
    <a href={url} target="_blank" rel="noreferrer" className="break-all text-blue-700 hover:underline">
      {url}
    </a>
  );
}

function ProblemItem({ problem }: { problem: SeoProblem }) {
  const [showAll, setShowAll] = useState(false);
  const places = showAll ? problem.pages : problem.pages.slice(0, PLACES_SHOWN);
  return (
    <li className="px-4 py-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={SEVERITY[problem.severity].tone}>{SEVERITY[problem.severity].label}</Badge>
        <h3 className="text-sm font-semibold text-slate-900">{problem.title}</h3>
        <span className="text-xs text-slate-500">{problem.pages.length} page(s)</span>
      </div>
      <p className="mt-1.5 text-sm text-slate-600">{problem.why}</p>
      <p className="mt-1 text-sm text-slate-800">
        <span className="font-semibold">How to fix: </span>
        {problem.fix}
      </p>
      <ul className="mt-2 space-y-1 text-xs">
        {places.map((place) => (
          <li key={place.url}>
            <PageLink url={place.url} />
            {place.detail && <span className="break-words text-slate-500"> · {place.detail}</span>}
          </li>
        ))}
      </ul>
      {problem.pages.length > PLACES_SHOWN && (
        <Button variant="ghost" size="sm" className="mt-1" onClick={() => setShowAll(!showAll)}>
          {showAll ? 'Show fewer' : `Show all ${problem.pages.length}`}
        </Button>
      )}
    </li>
  );
}

function ProblemsView({
  problems,
  page,
  onClearPage,
}: {
  problems: SeoProblem[];
  page: string | null;
  onClearPage: () => void;
}) {
  const [severity, setSeverity] = useState('');
  const shown = problems
    .filter((p) => !severity || p.severity === severity)
    .map((p) => (page ? { ...p, pages: p.pages.filter((place) => place.url === page) } : p))
    .filter((p) => p.pages.length > 0);
  // The list is sorted by seriousness, so the area with the worst problem comes first.
  const areas = [...new Set(shown.map((p) => p.area))];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="w-48">
          <Select
            aria-label="How serious"
            value={severity}
            onChange={(e) => setSeverity(e.target.value)}
            options={[
              { value: '', label: 'All problems' },
              { value: 'high', label: 'High only' },
              { value: 'medium', label: 'Medium only' },
              { value: 'low', label: 'Low only' },
            ]}
          />
        </div>
        {page && (
          <span className="flex min-w-0 items-center gap-2 text-xs text-slate-600">
            <span className="break-all">Only {page}</span>
            <Button variant="secondary" size="sm" onClick={onClearPage}>
              Show all pages
            </Button>
          </span>
        )}
      </div>
      {shown.length === 0 ? (
        <EmptyState
          title={problems.length === 0 ? 'No problems found' : 'No problems of this kind'}
          description={
            problems.length === 0 ? 'Every check passed on every page.' : 'Choose "All problems" to see the others.'
          }
        />
      ) : (
        areas.map((area) => {
          const items = shown.filter((p) => p.area === area);
          return (
            <GroupSection key={area} label={area} count={items.length}>
              <ul className="divide-y divide-slate-100">
                {items.map((p) => (
                  <ProblemItem key={p.code} problem={p} />
                ))}
              </ul>
            </GroupSection>
          );
        })
      )}
    </div>
  );
}

type View = 'problems' | 'pages' | 'suggestions';

function ReportView({ report }: { report: SeoReport }) {
  const { showToast } = useToast();
  const [view, setView] = useState<View>('problems');
  const [page, setPage] = useState<string | null>(null);
  const [exporting, setExporting] = useState<string | null>(null);
  const { problems, pages, notes, suggestions } = report.results;
  const score = scoreText(report.score);

  const download = async (format: 'pdf' | 'xlsx') => {
    setExporting(format);
    try {
      const url = URL.createObjectURL(
        await fetchAuthorizedBlob(`/api/v1/seo/reports/${report.id}/export?format=${format}`),
      );
      const a = document.createElement('a');
      a.href = url;
      a.download = `seo_report_${report.id}.${format}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      showToast({
        title: 'Download failed',
        message: err instanceof Error ? err.message : 'The report could not be downloaded.',
        variant: 'error',
      });
    } finally {
      setExporting(null);
    }
  };

  return (
    <div className="space-y-4">
      <Card>
        <CardBody className="flex flex-wrap items-center gap-x-10 gap-y-4">
          <div className="w-full sm:w-44">
            <p className="text-xs text-slate-500">SEO score</p>
            <p className="flex items-baseline gap-2">
              <span className={`text-3xl font-semibold tabular-nums ${score.color}`}>{report.score}</span>
              <span className="text-sm text-slate-500">of 100 · {score.word}</span>
            </p>
            <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200" aria-hidden="true">
              <div className={`h-full ${score.bar}`} style={{ width: `${report.score}%` }} />
            </div>
          </div>
          <dl className="flex flex-1 flex-wrap gap-x-8 gap-y-3">
            {[
              ['Pages checked', report.pages_checked, 'text-slate-900'],
              ['High', report.high_count, report.high_count ? 'text-red-700' : 'text-slate-900'],
              ['Medium', report.medium_count, report.medium_count ? 'text-amber-700' : 'text-slate-900'],
              ['Low', report.low_count, 'text-slate-900'],
            ].map(([label, value, color]) => (
              <div key={label}>
                <dt className="text-xs text-slate-500">{label}</dt>
                <dd className={`text-xl font-semibold tabular-nums ${color}`}>{value}</dd>
              </div>
            ))}
          </dl>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="secondary"
              icon={<Download className="h-4 w-4" />}
              loading={exporting === 'pdf'}
              onClick={() => void download('pdf')}
            >
              PDF
            </Button>
            <Button
              variant="secondary"
              icon={<FileSpreadsheet className="h-4 w-4" />}
              loading={exporting === 'xlsx'}
              onClick={() => void download('xlsx')}
            >
              Excel
            </Button>
          </div>
        </CardBody>
      </Card>

      {notes.length > 0 && (
        <Notice>
          <ul className="space-y-0.5 text-xs">
            {notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </Notice>
      )}

      <ChoiceTabs<View>
        label="Report view"
        value={view}
        onChange={setView}
        options={[
          { value: 'problems', label: `Problems (${problems.length})` },
          { value: 'pages', label: `Pages (${pages.length})` },
          ...(suggestions.length > 0
            ? [{ value: 'suggestions' as const, label: `AI suggestions (${suggestions.length})` }]
            : []),
        ]}
      />

      {view === 'problems' && (
        <ProblemsView problems={problems} page={page} onClearPage={() => setPage(null)} />
      )}
      {view === 'pages' && (
        <DataTable
          data={[...pages].sort((a, b) => a.score - b.score)}
          rowKey={(p) => p.url}
          columns={[
            {
              key: 'page',
              header: 'Page',
              render: (p) => (
                <>
                  <span className="block font-medium text-slate-900">{p.title || 'No title'}</span>
                  <span className="text-xs">
                    <PageLink url={p.url} />
                  </span>
                </>
              ),
            },
            {
              key: 'score',
              header: 'Score',
              render: (p) => (
                <span className={`font-semibold tabular-nums ${scoreText(p.score).color}`}>{p.score}</span>
              ),
            },
            {
              key: 'load',
              header: 'Load time',
              className: 'whitespace-nowrap',
              render: (p) => (p.load_ms ? `${(p.load_ms / 1000).toFixed(1)} s` : '—'),
            },
            {
              key: 'problems',
              header: 'Problems',
              render: (p) =>
                p.problem_count > 0 ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setPage(p.url);
                      setView('problems');
                    }}
                  >
                    Show {p.problem_count}
                  </Button>
                ) : (
                  'None'
                ),
            },
          ]}
        />
      )}
      {view === 'suggestions' && (
        <Card>
          <CardHeader
            title="Titles and descriptions written by AI"
            description="Read them before you use them. They do not change the score."
          />
          <ul className="divide-y divide-slate-100">
            {suggestions.map((s) => (
              <li key={s.url} className="space-y-1 px-5 py-3.5 text-sm">
                <span className="text-xs">
                  <PageLink url={s.url} />
                </span>
                <p className="font-semibold text-slate-900">{s.title}</p>
                <p className="text-slate-600">{s.description}</p>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

function ProjectSeo({ project }: { project: Project }) {
  const [searchParams, setSearchParams] = useSearchParams();
  const { activeJobs, lastFinishedJob, trackJob, cancelJob } = useBackgroundJobs();
  const [batches, setBatches] = useState<CrawlBatch[]>([]);
  const [batchId, setBatchId] = useState('');
  const [suggestTexts, setSuggestTexts] = useState(false);
  const [reports, setReports] = useState<SeoReportSummary[]>([]);
  const [report, setReport] = useState<SeoReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const projectId = project.id;
  const activeJob = activeJobs.find((j) => j.project_id === projectId && j.job_type === 'seo_check');
  const crawlJob = activeJobs.find((j) => j.project_id === projectId && j.job_type === 'website_crawl');
  const hasCrawl = batches.length > 0;
  const wantedId = Number(searchParams.get('report'));
  const reportId = (reports.find((r) => r.id === wantedId) ?? reports[0])?.id ?? null;

  const showReport = useCallback(
    (id: number) => setSearchParams({ project: String(projectId), report: String(id) }, { replace: true }),
    [projectId, setSearchParams],
  );

  const load = useCallback(async () => {
    try {
      const [foundBatches, foundReports] = await Promise.all([
        listCrawlBatches('frontend', projectId),
        listSeoReports(projectId),
      ]);
      setBatches(foundBatches);
      setBatchId((current) => current || String(foundBatches[0]?.id ?? ''));
      setReports(foundReports);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The SEO checks could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (lastFinishedJob?.project_id !== projectId) return;
    if (lastFinishedJob.job_type === 'website_crawl') {
      if (lastFinishedJob.status === 'failed') {
        setError(lastFinishedJob.error_details || 'The pages could not be found.');
      } else if (lastFinishedJob.status === 'completed' && !lastFinishedJob.result_reference?.pages_discovered) {
        setError('No pages were found. Check the website address of the project.');
      }
      void load();
      return;
    }
    if (lastFinishedJob.job_type !== 'seo_check') return;
    if (lastFinishedJob.status === 'failed') {
      setError(lastFinishedJob.error_details || 'The SEO check failed.');
      return;
    }
    const newId = lastFinishedJob.result_reference?.seo_report_id;
    if (typeof newId === 'number') void load().then(() => showReport(newId));
  }, [lastFinishedJob, projectId, load, showReport]);

  useEffect(() => {
    if (reportId === null) return;
    let stale = false;
    getSeoReport(reportId)
      .then((found) => {
        if (!stale) setReport(found);
      })
      .catch((err: unknown) => {
        if (!stale) setError(err instanceof Error ? err.message : 'The report could not be loaded.');
      });
    return () => {
      stale = true;
    };
  }, [reportId]);

  const start = async () => {
    setError(null);
    setStarting(true);
    try {
      trackJob(
        hasCrawl
          ? await enqueueSeoCheckJob(projectId, { crawl_batch_id: Number(batchId), suggest_texts: suggestTexts })
          : // Google sees only public pages, so this crawl needs no login.
            await enqueueCrawlJob(projectId, {
              auto_limits: true,
              browser: 'chromium',
              viewport_width: 1280,
              viewport_height: 720,
              auth_mode: 'none',
              check_seo: true,
              suggest_texts: suggestTexts,
            }),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The SEO check could not be started.');
    } finally {
      setStarting(false);
    }
  };

  if (loading) return <LoadingState title="Loading SEO checks" />;

  const reportName = (r: SeoReportSummary) => {
    const batch = batches.find((b) => b.id === r.crawl_batch_id);
    return `${formatDateTime(r.created_at)} · Score ${r.score}${batch ? ` · Crawl batch ${batch.number}` : ''}`;
  };
  const chosenBatch = batches.find((b) => String(b.id) === batchId);

  return (
    <div className="space-y-5">
      {error && <Notice tone="error">{error}</Notice>}

      <Card>
        <CardHeader
          title="Check the website"
          description="Opens every public page as a visitor on a phone. It only reads: nothing is clicked, filled in or changed."
        />
        <CardBody className="space-y-4">
          {hasCrawl ? (
            <div className="flex flex-wrap items-center gap-3">
              <div className="w-full sm:w-96">
                <BatchSelect batches={batches} value={batchId} onChange={setBatchId} />
              </div>
              <Button
                icon={<Play className="h-4 w-4" />}
                loading={starting}
                disabled={!!activeJob || !chosenBatch}
                onClick={() => void start()}
              >
                Run SEO Check
              </Button>
              {chosenBatch && (
                <span className="text-xs text-slate-500" title={batchLabel(chosenBatch)}>
                  {chosenBatch.page_count} page(s) in this crawl
                </span>
              )}
            </div>
          ) : (
            <>
              <ol className="space-y-1.5 text-sm text-slate-700">
                {[
                  'Find the pages: this website was not crawled yet, so its public pages are collected first.',
                  'Check the pages: starts by itself when the pages are found.',
                ].map((text, index) => (
                  <li key={text} className="flex items-start gap-2.5">
                    <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-blue-50 text-xs font-semibold text-blue-700">
                      {index + 1}
                    </span>
                    {text}
                  </li>
                ))}
              </ol>
              <Button
                icon={<Play className="h-4 w-4" />}
                loading={starting}
                disabled={!!crawlJob || !!activeJob}
                onClick={() => void start()}
              >
                Crawl &amp; Run SEO Check
              </Button>
            </>
          )}
          <Checkbox
            label="Also let AI suggest better titles and descriptions"
            description="Only for pages that need them. The problems and the score never come from AI."
            checked={suggestTexts}
            onChange={(e) => setSuggestTexts(e.target.checked)}
          />
          {crawlJob && (
            <JobProgress
              label="Finding the pages"
              percent={crawlJob.progress_percent}
              step={crawlJob.current_step}
              onCancel={() => void cancelJob(crawlJob.id)}
            />
          )}
          {activeJob && (
            <JobProgress
              label="SEO check is running"
              percent={activeJob.progress_percent}
              step={activeJob.current_step}
              onCancel={() => void cancelJob(activeJob.id)}
            />
          )}
        </CardBody>
      </Card>

      {reports.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-slate-900">Report</h2>
          <div className="w-full sm:w-96">
            <Select
              aria-label="SEO report"
              value={String(reportId)}
              onChange={(e) => showReport(Number(e.target.value))}
              options={reports.map((r) => ({ value: String(r.id), label: reportName(r) }))}
            />
          </div>
        </div>
      )}
      {/* Keyed by report: another report starts with its problems again. */}
      {report && report.id === reportId && <ReportView key={report.id} report={report} />}
    </div>
  );
}

/** Can Google find, read and show the public pages of the project's website? */
export function SeoTestingPage() {
  const { projects, project, loading, error, selectProject } = useSelectedProject();

  if (loading) return <LoadingState title="Loading SEO Testing" />;

  return (
    <>
      <PageHeader
        title="SEO Testing"
        actions={project && <ProjectPicker projects={projects} project={project} onSelect={selectProject} />}
      />
      {error && (
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}
      {project ? (
        <ProjectSeo key={project.id} project={project} />
      ) : (
        !error && (
          <EmptyState
            title="No projects available"
            description="Create a project in the Projects module first."
            icon={<Search className="h-5 w-5" />}
          />
        )
      )}
    </>
  );
}
