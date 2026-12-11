import { useCallback, useEffect, useMemo, useState } from 'react';
import { Eye, Globe, Play, RefreshCw, Search } from 'lucide-react';
import {
  listDiscoveredPages,
  listFrontendAuthProfiles,
  type DiscoveredPage,
  type FrontendAuthProfileSummary,
} from '../api/frontendDiscovery';
import { enqueueCrawlJob, listProjectJobs, type BackgroundJob } from '../api/jobsApi';
import { listProjects, type Project } from '../api/projects';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';
import { PageHeader } from '../components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  DataTable,
  EmptyState,
  Input,
  LoadingState,
  Modal,
  Select,
  useToast,
  type TableColumn,
} from '../components/ui';

interface DiscoveryHistoryEntry {
  timestamp: string;
  startUrl: string;
  pagesCount: number;
  status: 'completed' | 'failed';
  errorMessage?: string;
}

const VIEWPORT_PRESETS: Record<string, { width: number; height: number }> = {
  desktop: { width: 1280, height: 720 },
  tablet: { width: 768, height: 1024 },
  mobile: { width: 375, height: 812 },
};

export function FrontendTestingPage() {
  const { showToast } = useToast();
  const { activeJobs, lastFinishedJob, trackJob, cancelJob } = useBackgroundJobs();

  const [projects, setProjects] = useState<Project[]>([]);
  const [envFilter, setEnvFilter] = useState('');
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);

  const [startUrl, setStartUrl] = useState('');
  const [authProfiles, setAuthProfiles] = useState<FrontendAuthProfileSummary[]>([]);
  const [selectedAuthId, setSelectedAuthId] = useState('');
  const [maxDepth, setMaxDepth] = useState('2');
  const [maxPages, setMaxPages] = useState('20');
  const [timeoutMs, setTimeoutMs] = useState('15000');
  const [viewportPreset, setViewportPreset] = useState('desktop');

  const [pages, setPages] = useState<DiscoveredPage[]>([]);
  const [pageSearch, setPageSearch] = useState('');
  const [history, setHistory] = useState<DiscoveryHistoryEntry[]>([]);
  const [selectedPage, setSelectedPage] = useState<DiscoveredPage | null>(null);

  const [loadingInit, setLoadingInit] = useState(true);
  const [discovering, setDiscovering] = useState(false);
  const [urlError, setUrlError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const filteredProjects = useMemo(() => {
    if (!envFilter) return projects;
    return projects.filter((p) => p.environment_type === envFilter);
  }, [projects, envFilter]);

  const activeProject = useMemo(
    () => projects.find((p) => p.id === selectedProjectId) ?? null,
    [projects, selectedProjectId],
  );

  const loadProjects = useCallback(async () => {
    setLoadingInit(true);
    try {
      const list = await listProjects();
      setProjects(list);
      if (list.length > 0) {
        setSelectedProjectId((prev) => prev ?? list[0].id);
        setStartUrl((prev) => prev || list[0].base_url);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load projects.');
    } finally {
      setLoadingInit(false);
    }
  }, []);

  const loadProjectDiscoveryData = useCallback(async (projectId: number) => {
    try {
      const [discovered, profiles, recentJobs] = await Promise.all([
        listDiscoveredPages(projectId),
        listFrontendAuthProfiles(projectId),
        listProjectJobs(projectId, 10).catch(() => [] as BackgroundJob[]),
      ]);
      setPages(discovered);
      setAuthProfiles(profiles);
      const crawlHistory: DiscoveryHistoryEntry[] = recentJobs
        .filter((j) => j.job_type === 'website_crawl')
        .map((j) => ({
          timestamp: j.completed_at || j.started_at || j.created_at,
          startUrl: j.current_step || discovered[0]?.url || '',
          pagesCount: Number((j.result_reference as { pages_discovered?: number } | null)?.pages_discovered ?? 0),
          status: j.status === 'failed' || j.status === 'cancelled' ? 'failed' : 'completed',
          errorMessage: j.error_details ?? undefined,
        }));
      if (crawlHistory.length > 0) {
        setHistory(crawlHistory);
      } else if (discovered.length > 0) {
        const latestTs = discovered[discovered.length - 1].discovered_at;
        setHistory((prev) => {
          if (prev.length > 0) return prev;
          return [
            {
              timestamp: latestTs,
              startUrl: discovered[0].url,
              pagesCount: discovered.length,
              status: 'completed',
            },
          ];
        });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load discovery state.');
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (selectedProjectId !== null) {
      const proj = projects.find((p) => p.id === selectedProjectId);
      if (proj) setStartUrl(proj.base_url);
      setHistory([]);
      void loadProjectDiscoveryData(selectedProjectId);
    } else {
      setPages([]);
      setAuthProfiles([]);
    }
  }, [selectedProjectId, projects, loadProjectDiscoveryData]);

  const activeCrawlJob =
    activeJobs.find(
      (j) => j.project_id === selectedProjectId && j.job_type === 'website_crawl',
    ) ?? null;

  useEffect(() => {
    if (
      lastFinishedJob &&
      lastFinishedJob.project_id === selectedProjectId &&
      lastFinishedJob.job_type === 'website_crawl'
    ) {
      if (lastFinishedJob.status === 'failed' && lastFinishedJob.error_details) {
        setError(lastFinishedJob.error_details);
      }
      void loadProjectDiscoveryData(selectedProjectId);
    }
  }, [lastFinishedJob, selectedProjectId, loadProjectDiscoveryData]);

  const handleStartDiscovery = async () => {
    if (selectedProjectId === null) return;
    setUrlError(null);
    setError(null);

    const trimmedUrl = startUrl.trim();
    if (!trimmedUrl) {
      setUrlError('Website URL is required.');
      return;
    }
    try {
      const parsed = new URL(trimmedUrl);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        setUrlError('URL must start with http:// or https://.');
        return;
      }
    } catch {
      setUrlError('Enter a valid Website URL.');
      return;
    }

    const vp = VIEWPORT_PRESETS[viewportPreset] || VIEWPORT_PRESETS.desktop;
    setDiscovering(true);
    try {
      const job = await enqueueCrawlJob(selectedProjectId, {
        start_url: trimmedUrl,
        max_depth: Number(maxDepth) || 2,
        max_pages: Number(maxPages) || 20,
        timeout_ms: Number(timeoutMs) || 15000,
        browser: 'chromium',
        viewport_width: vp.width,
        viewport_height: vp.height,
      });
      trackJob(job);
      showToast({
        title: `Discovery Job #${job.id} queued`,
        message: 'Crawling runs in the background — you can navigate away safely.',
        variant: 'info',
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to enqueue discovery.';
      setError(msg);
      showToast({ title: 'Discovery failed', message: msg, variant: 'error' });
    } finally {
      setDiscovering(false);
    }
  };

  const filteredPages = useMemo(() => {
    const q = pageSearch.trim().toLowerCase();
    if (!q) return pages;
    return pages.filter(
      (p) =>
        p.url.toLowerCase().includes(q) ||
        p.route_path.toLowerCase().includes(q) ||
        (p.title ?? '').toLowerCase().includes(q),
    );
  }, [pages, pageSearch]);

  const pageColumns: TableColumn<DiscoveredPage>[] = [
    {
      key: 'url',
      header: 'Page URL & Route',
      render: (p) => (
        <div>
          <div className="font-medium text-slate-900">{p.route_path}</div>
          <div className="font-mono text-xs text-slate-500">{p.url}</div>
        </div>
      ),
    },
    {
      key: 'title',
      header: 'Page Title',
      render: (p) => p.title ?? <span className="text-slate-400">Untitled</span>,
    },
    {
      key: 'http_status',
      header: 'HTTP Status',
      render: (p) =>
        p.http_status ? (
          <Badge tone={p.http_status < 400 ? 'green' : 'red'}>{p.http_status}</Badge>
        ) : (
          <Badge tone="neutral">—</Badge>
        ),
    },
    {
      key: 'auth',
      header: 'Access',
      render: (p) => (
        <Badge tone={p.requires_auth ? 'amber' : 'blue'}>
          {p.requires_auth ? 'Auth Required' : 'Public'}
        </Badge>
      ),
    },
    {
      key: 'elements',
      header: 'DOM Summary',
      render: (p) => {
        const forms = p.interactive_elements?.forms?.length ?? 0;
        const buttons = p.interactive_elements?.buttons?.length ?? 0;
        const links = p.navigation_links?.length ?? 0;
        return (
          <span className="text-xs text-slate-600">
            {forms} forms · {buttons} buttons · {links} links
          </span>
        );
      },
    },
    {
      key: 'actions',
      header: 'Details',
      className: 'text-right',
      render: (p) => (
        <Button
          variant="ghost"
          size="sm"
          icon={<Eye className="h-3.5 w-3.5" />}
          onClick={() => setSelectedPage(p)}
        >
          Inspect
        </Button>
      ),
    },
  ];

  if (loadingInit) {
    return <LoadingState title="Loading Frontend Discovery" />;
  }

  return (
    <>
      <PageHeader
        title="Frontend Website Discovery"
        description="Crawl authorized internal routes with Playwright Chromium and inspect DOM forms, inputs, and interactive elements."
        badge={
          activeProject ? (
            <Badge tone={activeProject.environment_type === 'production' ? 'red' : 'blue'}>
              {activeProject.environment_type}
            </Badge>
          ) : undefined
        }
        actions={
          selectedProjectId !== null && (
            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void loadProjectDiscoveryData(selectedProjectId)}
              disabled={discovering}
            >
              Reload Pages
            </Button>
          )
        }
      />

      {projects.length === 0 ? (
        <EmptyState
          title="No projects available"
          description="Create a project first in the Projects module before running website discovery."
          icon={<Globe className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-6">
          <Card>
            <CardHeader
              title="Discovery Configuration"
              description="Configure target URL, environment, crawl limits, and viewport."
            />
            <CardBody className="space-y-4">
              {error && (
                <div
                  role="alert"
                  className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-700"
                >
                  {error}
                </div>
              )}

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <Select
                  label="Environment Filter"
                  value={envFilter}
                  onChange={(e) => {
                    setEnvFilter(e.target.value);
                    const nextList = e.target.value
                      ? projects.filter((p) => p.environment_type === e.target.value)
                      : projects;
                    if (nextList.length > 0) setSelectedProjectId(nextList[0].id);
                  }}
                  options={[
                    { value: '', label: 'All Environments' },
                    { value: 'staging', label: 'Staging' },
                    { value: 'qa', label: 'QA' },
                    { value: 'sandbox', label: 'Sandbox' },
                    { value: 'production', label: 'Production' },
                  ]}
                />

                <Select
                  label="Project"
                  value={selectedProjectId ? String(selectedProjectId) : ''}
                  onChange={(e) => setSelectedProjectId(Number(e.target.value))}
                  options={filteredProjects.map((p) => ({
                    value: String(p.id),
                    label: `${p.name} (${p.environment_type})`,
                  }))}
                />

                <Select
                  label="Authentication Profile"
                  value={selectedAuthId}
                  onChange={(e) => setSelectedAuthId(e.target.value)}
                  hint={
                    selectedAuthId
                      ? 'Note: /frontend/discover currently crawls without auto-applying auth profiles.'
                      : 'Optional frontend login profile'
                  }
                  options={[
                    { value: '', label: 'None (Public Crawl)' },
                    ...authProfiles.map((ap) => ({
                      value: String(ap.id),
                      label: `${ap.name} (${ap.auth_type})`,
                    })),
                  ]}
                />
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-4">
                <div className="sm:col-span-2">
                  <Input
                    label="Website URL"
                    placeholder="https://example.com"
                    value={startUrl}
                    onChange={(e) => setStartUrl(e.target.value)}
                    error={urlError ?? undefined}
                    disabled={discovering}
                  />
                </div>
                <Select
                  label="Viewport"
                  value={viewportPreset}
                  onChange={(e) => setViewportPreset(e.target.value)}
                  disabled={discovering}
                  options={[
                    { value: 'desktop', label: 'Desktop (1280×720)' },
                    { value: 'tablet', label: 'Tablet (768×1024)' },
                    { value: 'mobile', label: 'Mobile (375×812)' },
                  ]}
                />
                <Input
                  label="Max Depth (0–5)"
                  type="number"
                  min={0}
                  max={5}
                  value={maxDepth}
                  onChange={(e) => setMaxDepth(e.target.value)}
                  disabled={discovering}
                />
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-4 items-end">
                <Input
                  label="Max Pages (1–200)"
                  type="number"
                  min={1}
                  max={200}
                  value={maxPages}
                  onChange={(e) => setMaxPages(e.target.value)}
                  disabled={discovering}
                />
                <Input
                  label="Timeout (ms)"
                  type="number"
                  min={1000}
                  max={60000}
                  value={timeoutMs}
                  onChange={(e) => setTimeoutMs(e.target.value)}
                  disabled={discovering}
                />
                <div className="sm:col-span-2 flex justify-end">
                  <Button
                    variant="primary"
                    size="lg"
                    loading={discovering || Boolean(activeCrawlJob)}
                    icon={<Play className="h-4 w-4" />}
                    onClick={() => void handleStartDiscovery()}
                    disabled={selectedProjectId === null || Boolean(activeCrawlJob)}
                  >
                    {activeCrawlJob
                      ? `Crawling (${activeCrawlJob.progress_percent}%)...`
                      : discovering
                        ? 'Queueing Discovery...'
                        : 'Start Discovery'}
                  </Button>
                </div>
              </div>

              {activeCrawlJob && (
                <div className="rounded-lg border border-blue-200 bg-blue-50 p-3.5 text-xs">
                  <div className="flex items-center justify-between gap-2 mb-1.5">
                    <span className="font-semibold text-blue-900">
                      Background Crawl Job #{activeCrawlJob.id} ({activeCrawlJob.status}) —{' '}
                      {activeCrawlJob.progress_percent}%
                    </span>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => void cancelJob(activeCrawlJob.id)}
                    >
                      Cancel
                    </Button>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-blue-100">
                    <div
                      className="h-full bg-blue-600 transition-all"
                      style={{ width: `${activeCrawlJob.progress_percent}%` }}
                    />
                  </div>
                  <p className="mt-1.5 text-blue-700">
                    {activeCrawlJob.current_step ?? 'Processing in Celery worker...'}
                  </p>
                </div>
              )}
            </CardBody>
          </Card>

          {discovering && (
            <LoadingState
              title="Playwright Discovery in Progress"
              description="Launching Chromium, validating target URLs, and inspecting DOM forms and links..."
            />
          )}

          {history.length > 0 && (
            <Card>
              <CardHeader title="Discovery History" description="Recent crawl runs for this project." />
              <CardBody className="divide-y divide-slate-100 py-2">
                {history.map((item, idx) => (
                  <div
                    key={`${item.timestamp}-${idx}`}
                    className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs"
                  >
                    <div className="flex items-center gap-2.5">
                      <Badge tone={item.status === 'completed' ? 'green' : 'red'}>
                        {item.status}
                      </Badge>
                      <span className="font-mono text-slate-700">{item.startUrl}</span>
                    </div>
                    <div className="text-slate-500">
                      {item.status === 'completed'
                        ? `${item.pagesCount} page(s) discovered`
                        : item.errorMessage}{' '}
                      · {new Date(item.timestamp).toLocaleString()}
                    </div>
                  </div>
                ))}
              </CardBody>
            </Card>
          )}

          <Card>
            <CardHeader
              title={`Discovered Pages (${filteredPages.length})`}
              description="Persisted routes and DOM metadata stored in MySQL."
              action={
                <div className="relative w-64">
                  <Input
                    aria-label="Search discovered pages"
                    placeholder="Filter by route or title..."
                    value={pageSearch}
                    onChange={(e) => setPageSearch(e.target.value)}
                    className="pl-8"
                  />
                  <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
                </div>
              }
            />
            <CardBody className="p-0">
              <DataTable
                columns={pageColumns}
                data={filteredPages}
                rowKey={(p) => p.id}
                emptyTitle="No discovered pages yet"
                emptyDescription="Click Start Discovery above to crawl internal routes for this project."
              />
            </CardBody>
          </Card>
        </div>
      )}

      <Modal
        open={Boolean(selectedPage)}
        onClose={() => setSelectedPage(null)}
        title={selectedPage?.title || selectedPage?.route_path || 'Page Details'}
        description={selectedPage?.url}
        maxWidthClass="max-w-2xl"
      >
        {selectedPage && (
          <div className="space-y-4 text-xs">
            <div className="flex flex-wrap gap-2">
              <Badge tone={selectedPage.http_status && selectedPage.http_status < 400 ? 'green' : 'neutral'}>
                HTTP {selectedPage.http_status ?? 'N/A'}
              </Badge>
              <Badge tone={selectedPage.requires_auth ? 'amber' : 'blue'}>
                {selectedPage.requires_auth ? 'Auth Required' : 'Public'}
              </Badge>
            </div>

            <div>
              <h4 className="font-semibold text-slate-900 mb-1">
                Forms ({selectedPage.interactive_elements?.forms?.length ?? 0})
              </h4>
              {(selectedPage.interactive_elements?.forms ?? []).length === 0 ? (
                <p className="text-slate-500">No forms detected.</p>
              ) : (
                <div className="space-y-2">
                  {(selectedPage.interactive_elements?.forms ?? []).map((f, i) => (
                    <div key={i} className="rounded-lg border border-slate-200 bg-slate-50 p-2.5">
                      <div className="font-medium text-slate-800">
                        Form #{f.index + 1} ({f.method.toUpperCase()}) {f.action ?? ''}
                      </div>
                      <div className="mt-1 text-slate-600">
                        Fields:{' '}
                        {f.fields.map((fld) => `${fld.name || fld.id || fld.type} (${fld.type})`).join(', ') || 'None'}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div>
              <h4 className="font-semibold text-slate-900 mb-1">
                Buttons & Interactive Elements ({selectedPage.interactive_elements?.buttons?.length ?? 0})
              </h4>
              {(selectedPage.interactive_elements?.buttons ?? []).length === 0 ? (
                <p className="text-slate-500">No buttons detected.</p>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {(selectedPage.interactive_elements?.buttons ?? []).map((btn, idx) => (
                    <Badge key={idx} tone="neutral">
                      {btn.text || btn.aria_label || btn.id || btn.tag}
                    </Badge>
                  ))}
                </div>
              )}
            </div>

            <div>
              <h4 className="font-semibold text-slate-900 mb-1">
                Navigation Links ({selectedPage.navigation_links.length})
              </h4>
              <ul className="max-h-36 overflow-y-auto space-y-1 font-mono text-[11px] text-slate-600">
                {selectedPage.navigation_links.map((link) => (
                  <li key={link}>{link}</li>
                ))}
              </ul>
            </div>
          </div>
        )}
      </Modal>
    </>
  );
}
