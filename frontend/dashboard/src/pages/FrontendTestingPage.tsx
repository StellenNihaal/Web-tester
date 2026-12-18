import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Eye, History, KeyRound, Play, RefreshCw, Search } from 'lucide-react';
import {
  listDiscoveredPages,
  listFrontendAuthProfiles,
  needsLogin,
  type DiscoveredPage,
  type FrontendAuthProfileSummary,
} from '../api/frontendDiscovery';
import { listCrawlBatches, type CrawlBatch } from '../api/crawlBatches';
import {
  enqueueCrawlJob,
  listProjectJobs,
  type BackgroundJob,
  type CrawlAuthentication,
} from '../api/jobsApi';
import type { Project } from '../api/projects';
import { testingPath } from '../components/testing/testingPaths';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';
import { ProjectLogins, type SaveTypedLogin } from '../components/projects/ProjectLogins';
import { formatDateTime } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { groupByCategory, pageCategoryLabel, statusLabel } from '../components/testing/grouping';
import { BatchSelect } from '../components/testing/TestCaseGroups';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  ChoiceTabs,
  CollapsibleCard,
  DataTable,
  EmptyState,
  GroupSection,
  MoreOptions,
  Input,
  JobProgress,
  Modal,
  Notice,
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

const PUBLIC_ONLY = 'none';

const VIEWPORT_PRESETS: Record<string, { width: number; height: number }> = {
  desktop: { width: 1280, height: 720 },
  tablet: { width: 768, height: 1024 },
  mobile: { width: 375, height: 812 },
};

export interface FrontendTestingPageProps {
  project: Project;
  onProjectUpdated: (project: Project) => void;
}

/** Step 1 of Frontend Testing: the website login and the crawl. */
export function FrontendTestingPage({ project, onProjectUpdated }: FrontendTestingPageProps) {
  const navigate = useNavigate();
  const { showToast } = useToast();
  const { activeJobs, lastFinishedJob, trackJob, cancelJob } = useBackgroundJobs();

  const projectId = project.id;
  const [startUrl, setStartUrl] = useState(project.base_url);
  const [authProfiles, setAuthProfiles] = useState<FrontendAuthProfileSummary[]>([]);
  const [selectedAuthId, setSelectedAuthId] = useState('');
  const saveTypedLogin = useRef<SaveTypedLogin | null>(null);
  // null until the saved logins are known: the form opens by itself only when there is none.
  const [loginOpen, setLoginOpen] = useState<boolean | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [confirmProductionSignup, setConfirmProductionSignup] = useState(false);
  const [generateTests, setGenerateTests] = useState(true);
  const [authResult, setAuthResult] = useState<CrawlAuthentication | null>(null);
  const [autoLimits, setAutoLimits] = useState(true);
  const [maxDepth, setMaxDepth] = useState('2');
  const [maxPages, setMaxPages] = useState('20');
  const [timeoutMs, setTimeoutMs] = useState('15000');
  const [viewportPreset, setViewportPreset] = useState('desktop');

  const [pages, setPages] = useState<DiscoveredPage[]>([]);
  const [batches, setBatches] = useState<CrawlBatch[]>([]);
  const [batchId, setBatchId] = useState('');
  const [pageSearch, setPageSearch] = useState('');
  const [accessFilter, setAccessFilter] = useState<'all' | 'login' | 'public'>('all');
  const [history, setHistory] = useState<DiscoveryHistoryEntry[]>([]);
  const [selectedPage, setSelectedPage] = useState<DiscoveredPage | null>(null);

  const [discovering, setDiscovering] = useState(false);
  const [urlError, setUrlError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Only relevant when this crawl could create an account on a live site.
  const mayConfirmSignup =
    project.environment_type === 'production' &&
    Boolean(project.signup_email) &&
    selectedAuthId === '' &&
    authProfiles.length === 0;

  const handleProfilesChanged = useCallback((profiles: FrontendAuthProfileSummary[]) => {
    const logins = profiles.filter((p) => p.module_type !== 'backend');
    setAuthProfiles(logins);
    setLoginOpen((prev) => prev ?? logins.length === 0);
    // The chosen login may just have been deleted.
    setSelectedAuthId((prev) =>
      prev === '' || prev === PUBLIC_ONLY || logins.some((p) => String(p.id) === prev) ? prev : '',
    );
  }, []);

  const loadProjectDiscoveryData = useCallback(async (projectId: number) => {
    try {
      const batchList = await listCrawlBatches('frontend', projectId);
      const newest = batchList[0]?.id;
      const [discovered, profiles, recentJobs] = await Promise.all([
        listDiscoveredPages(projectId, newest),
        listFrontendAuthProfiles(projectId),
        listProjectJobs(projectId, 10).catch(() => [] as BackgroundJob[]),
      ]);
      setBatches(batchList);
      setBatchId(newest ? String(newest) : '');
      setPages(discovered);
      setAuthProfiles(profiles);
      const lastCrawl = recentJobs.find((j) => j.job_type === 'website_crawl');
      setAuthResult(
        (lastCrawl?.result_reference?.authentication as CrawlAuthentication | undefined) ?? null,
      );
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
    void loadProjectDiscoveryData(projectId);
  }, [projectId, loadProjectDiscoveryData]);

  const activeCrawlJob =
    activeJobs.find(
      (j) => j.project_id === projectId && j.job_type === 'website_crawl',
    ) ?? null;

  useEffect(() => {
    if (
      lastFinishedJob &&
      lastFinishedJob.project_id === projectId &&
      lastFinishedJob.job_type === 'website_crawl'
    ) {
      if (lastFinishedJob.status === 'failed' && lastFinishedJob.error_details) {
        setError(lastFinishedJob.error_details);
      }
      void loadProjectDiscoveryData(projectId);
    }
  }, [lastFinishedJob, projectId, loadProjectDiscoveryData]);

  const handleStartDiscovery = async () => {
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
      const typedLogin = selectedAuthId === PUBLIC_ONLY ? null : await saveTypedLogin.current?.();
      const loginId = typedLogin?.id ?? (Number(selectedAuthId) || null);
      const job = await enqueueCrawlJob(projectId, {
        start_url: trimmedUrl,
        auto_limits: autoLimits,
        ...(autoLimits
          ? {}
          : {
              max_depth: Number(maxDepth) || 2,
              max_pages: Number(maxPages) || 20,
              timeout_ms: Number(timeoutMs) || 15000,
            }),
        browser: 'chromium',
        viewport_width: vp.width,
        viewport_height: vp.height,
        auth_mode: selectedAuthId === PUBLIC_ONLY ? 'none' : 'auto',
        auth_profile_id: loginId,
        confirm_production_signup: mayConfirmSignup && confirmProductionSignup,
        generate_tests: generateTests,
      });
      setConfirmProductionSignup(false);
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

  const showBatch = async (value: string) => {
    setBatchId(value);
    setPages([]);
    try {
      setPages(await listDiscoveredPages(projectId, Number(value)));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load the pages of this crawl.');
    }
  };

  const filteredPages = useMemo(() => {
    const q = pageSearch.trim().toLowerCase();
    return pages.filter(
      (p) =>
        (accessFilter === 'all' || needsLogin(p) === (accessFilter === 'login')) &&
        (p.url.toLowerCase().includes(q) ||
        p.route_path.toLowerCase().includes(q) ||
        (p.title ?? '').toLowerCase().includes(q)),
    );
  }, [pages, pageSearch, accessFilter]);
  const pagesNarrowed = pageSearch.trim() !== '' || accessFilter !== 'all';
  const signedIn = authResult?.status === 'signed_in' || authResult?.status === 'signed_up';
  const loginPageCount = pages.filter(needsLogin).length;

  const pageColumns: TableColumn<DiscoveredPage>[] = [
    {
      key: 'url',
      header: 'Page',
      render: (p) => (
        <div title={p.url}>
          <div className="break-all font-medium text-slate-900">{p.route_path}</div>
          <div className="text-xs text-slate-500">{p.title ?? 'Untitled'}</div>
        </div>
      ),
    },
    {
      key: 'http_status',
      header: 'Opened',
      render: (p) =>
        p.http_status ? (
          <Badge tone={p.http_status < 400 ? 'green' : 'red'}>
            {p.http_status < 400 ? 'OK' : `Error ${p.http_status}`}
          </Badge>
        ) : (
          <Badge tone="neutral">—</Badge>
        ),
    },
    {
      key: 'auth',
      header: 'Access',
      render: (p) => (
        <Badge tone={needsLogin(p) ? 'amber' : 'blue'}>
          {needsLogin(p) ? 'Needs login' : 'Public'}
        </Badge>
      ),
    },
    {
      key: 'elements',
      header: 'On the page',
      render: (p) => {
        const forms = p.interactive_elements?.forms?.length ?? 0;
        const buttons = p.interactive_elements?.buttons?.length ?? 0;
        const links = p.navigation_links?.length ?? 0;
        return (
          <span className="whitespace-nowrap text-xs text-slate-600">
            {forms} forms · {buttons} buttons · {links} links
          </span>
        );
      },
    },
    {
      key: 'actions',
      header: '',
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

  return (
    <>
      <PageHeader
        section
        title="Login & Crawl"
        description="Save the website login, then let the crawler find the pages to test."
        badge={
          <Badge tone={project.environment_type === 'production' ? 'red' : 'blue'}>
            {statusLabel(project.environment_type)}
          </Badge>
        }
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void loadProjectDiscoveryData(projectId)}
              disabled={discovering}
            >
              Reload Pages
            </Button>
            {pages.length > 0 && (
              <Button
                variant="secondary"
                size="sm"
                icon={<ArrowRight className="h-3.5 w-3.5" />}
                onClick={() => navigate(testingPath('frontend', 'test-cases', { projectId }))}
              >
                Next: Test Cases
              </Button>
            )}
          </>
        }
      />

      <div className="space-y-5">
        <CollapsibleCard
          title="Website login"
          icon={<KeyRound className="h-4 w-4" />}
          summary={
            authProfiles.length > 0
              ? `Saved: ${authProfiles.map((p) => p.name).join(', ')}. Open to add, test or delete a login.`
              : project.signup_email
                ? 'No login saved. A test account is created with the test inbox if the site has a sign-up form.'
                : 'Needed only to test pages behind a login. Stored encrypted.'
          }
          open={loginOpen ?? false}
          onToggle={setLoginOpen}
        >
          <ProjectLogins
            project={project}
            modules={['frontend']}
            onProjectUpdated={onProjectUpdated}
            onProfilesChanged={handleProfilesChanged}
            saveTypedLoginRef={saveTypedLogin}
          />
        </CollapsibleCard>

        <Card>
          <CardHeader
            title="Crawl the website"
            description="Opens the pages of this website and lists them below."
          />
          <CardBody className="space-y-4">
            {error && <Notice tone="error">{error}</Notice>}

            <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)_auto]">
              <Input
                label="Website URL"
                placeholder="https://example.com"
                value={startUrl}
                onChange={(e) => setStartUrl(e.target.value)}
                error={urlError ?? undefined}
                disabled={discovering}
              />
              <Select
                label="Login"
                value={selectedAuthId}
                onChange={(e) => setSelectedAuthId(e.target.value)}
                hint={
                  selectedAuthId === PUBLIC_ONLY
                    ? 'Only pages that need no login are crawled.'
                    : selectedAuthId
                      ? 'Logs in with this account, then crawls public and signed-in pages.'
                      : authProfiles.length > 0
                        ? 'Uses the saved login.'
                        : project.signup_email
                          ? 'Creates one test account with the project’s test inbox if the site has a sign-up form.'
                          : 'No login or test inbox is saved, so only public pages are crawled. Add one above.'
                }
                options={[
                  { value: '', label: 'Automatic' },
                  { value: PUBLIC_ONLY, label: 'None (public pages only)' },
                  ...authProfiles.map((ap) => ({
                    value: String(ap.id),
                    label: `${ap.name} (${ap.auth_type})`,
                  })),
                ]}
              />
              <Button
                variant="primary"
                className="w-full md:mt-[1.375rem] md:w-auto"
                loading={discovering || Boolean(activeCrawlJob)}
                icon={<Play className="h-4 w-4" />}
                onClick={() => void handleStartDiscovery()}
                disabled={Boolean(activeCrawlJob)}
              >
                {activeCrawlJob
                  ? `Crawling (${activeCrawlJob.progress_percent}%)...`
                  : discovering
                    ? 'Starting...'
                    : 'Start Discovery'}
              </Button>
            </div>

            <label className="flex items-start gap-2.5 text-sm text-slate-700">
              <input
                type="checkbox"
                className="mt-0.5 shrink-0"
                checked={generateTests}
                onChange={(e) => setGenerateTests(e.target.checked)}
                disabled={discovering}
              />
              Generate tests for every page afterwards (they run only when you click Execute)
            </label>
            {mayConfirmSignup && (
              <label className="flex items-start gap-2.5 text-sm text-amber-800">
                <input
                  type="checkbox"
                  className="mt-0.5 shrink-0"
                  checked={confirmProductionSignup}
                  onChange={(e) => setConfirmProductionSignup(e.target.checked)}
                  disabled={discovering}
                />
                <span>
                  This is a production site: allow this crawl to create one real account with{' '}
                  {project.signup_email}
                </span>
              </label>
            )}

            <MoreOptions label="Screen size and crawl limits">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Select
                  label="Screen size"
                  value={viewportPreset}
                  onChange={(e) => setViewportPreset(e.target.value)}
                  disabled={discovering}
                  options={[
                    { value: 'desktop', label: 'Desktop (1280×720)' },
                    { value: 'tablet', label: 'Tablet (768×1024)' },
                    { value: 'mobile', label: 'Mobile (375×812)' },
                  ]}
                />
                <Select
                  label="How much to crawl"
                  value={autoLimits ? 'auto' : 'manual'}
                  onChange={(e) => setAutoLimits(e.target.value === 'auto')}
                  disabled={discovering}
                  hint={
                    autoLimits
                      ? 'Opens pages until there is nothing new to find (at most 300 pages). A large site can take up to an hour.'
                      : undefined
                  }
                  options={[
                    { value: 'auto', label: 'Automatic' },
                    { value: 'manual', label: 'Set limits myself' },
                  ]}
                />
              </div>
              {!autoLimits && (
                <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <Input
                    label="Max Depth (0–5)"
                    hint="How many clicks away from the first page."
                    type="number"
                    min={0}
                    max={5}
                    value={maxDepth}
                    onChange={(e) => setMaxDepth(e.target.value)}
                    disabled={discovering}
                  />
                  <Input
                    label="Max Pages (1–200)"
                    hint="The crawl stops after this many pages."
                    type="number"
                    min={1}
                    max={200}
                    value={maxPages}
                    onChange={(e) => setMaxPages(e.target.value)}
                    disabled={discovering}
                  />
                  <Input
                    label="Timeout (ms)"
                    hint="How long to wait for one page. 1000 = 1 second."
                    type="number"
                    min={1000}
                    max={60000}
                    value={timeoutMs}
                    onChange={(e) => setTimeoutMs(e.target.value)}
                    disabled={discovering}
                  />
                </div>
              )}
            </MoreOptions>

            {activeCrawlJob && (
              <JobProgress
                label={`Crawl job #${activeCrawlJob.id} (${activeCrawlJob.status})`}
                percent={activeCrawlJob.progress_percent}
                step={activeCrawlJob.current_step}
                onCancel={() => void cancelJob(activeCrawlJob.id)}
              />
            )}

            {authResult && !activeCrawlJob && (
              <div role="status">
                <Notice tone={signedIn ? 'success' : 'warning'}>
                  <span className="font-semibold">Last crawl: </span>
                  {authResult.message}{' '}
                  {signedIn
                    ? `${authResult.signed_in_pages} signed-in page(s) found.`
                    : 'Only public pages were crawled.'}
                  {!signedIn && authProfiles.length > 0 && !loginOpen && (
                    <div className="mt-2">
                      <Button variant="secondary" size="sm" onClick={() => setLoginOpen(true)}>
                        Check the saved login
                      </Button>
                    </div>
                  )}
                </Notice>
              </div>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader
            title={`Discovered Pages (${filteredPages.length})`}
            description="Every crawl is a batch of its own, with its own pages and page categories."
            action={
              batches.length > 0 && (
                <div className="w-full sm:w-72">
                  <BatchSelect
                    batches={batches}
                    value={batchId}
                    onChange={(value) => void showBatch(value)}
                  />
                </div>
              )
            }
          />
          <CardBody className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <ChoiceTabs
                label="Access"
                value={accessFilter}
                onChange={setAccessFilter}
                options={[
                  { value: 'all', label: `All (${pages.length})` },
                  { value: 'login', label: `Needs login (${loginPageCount})` },
                  { value: 'public', label: `Public (${pages.length - loginPageCount})` },
                ]}
              />
              <div className="relative w-full sm:w-72">
                <Input
                  aria-label="Search discovered pages"
                  placeholder="Search page or title..."
                  value={pageSearch}
                  onChange={(e) => setPageSearch(e.target.value)}
                  className="pl-9"
                />
                <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
              </div>
            </div>
            {filteredPages.length === 0 && (
              <EmptyState
                title="No pages to show"
                description={
                  accessFilter === 'login' && pages.length > 0
                    ? 'This crawl did not get behind a login. Save a working login above and crawl again.'
                    : 'Click Start Discovery above to crawl this website. Pages of the oldest crawls may not have been kept.'
                }
              />
            )}
            {groupByCategory(filteredPages, (p) => p.category ?? 'other').map((group) => (
              <GroupSection
                // Long lists start folded; searching or filtering unfolds what was found.
                key={`${batchId}-${group.category}-${pagesNarrowed}`}
                label={pageCategoryLabel(group.category)}
                count={group.items.length}
                defaultOpen={pagesNarrowed || pages.length <= 12}
              >
                <DataTable flush columns={pageColumns} data={group.items} rowKey={(p) => p.id} />
              </GroupSection>
            ))}
          </CardBody>
        </Card>

        {history.length > 0 && (
          <CollapsibleCard
            title="Discovery History"
            icon={<History className="h-4 w-4" />}
            summary={`The last ${history.length} crawl(s) of this project.`}
            open={historyOpen}
            onToggle={setHistoryOpen}
          >
            <div className="divide-y divide-slate-100">
              {history.map((item, idx) => (
                <div
                  key={`${item.timestamp}-${idx}`}
                  className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs first:pt-0 last:pb-0"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <Badge tone={item.status === 'completed' ? 'green' : 'red'}>{item.status}</Badge>
                    <span className="min-w-0 break-words text-slate-700">{item.startUrl}</span>
                  </div>
                  <div className="text-slate-500">
                    {item.status === 'completed'
                      ? `${item.pagesCount} page(s) discovered`
                      : item.errorMessage}{' '}
                    · {formatDateTime(item.timestamp)}
                  </div>
                </div>
              ))}
            </div>
          </CollapsibleCard>
        )}
      </div>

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
              <Badge tone={needsLogin(selectedPage) ? 'amber' : 'blue'}>
                {needsLogin(selectedPage) ? 'Needs login' : 'Public'}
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
